# We use the Python ctypes module to define the binary formats of
# the data that goes into the log. As they're defined with python fields,
# after they're initialized, you can just use the fields and python handles
# the interpretation to C binary format.
#
# To use these for I/O, you'll use python binary files.
# For writing them, open a file for writing in binary mode 
# and use the write method of the structure, e.g.:
#
# f = open(filename, "wb")
# f.write(checkpoint)
#
# For reading them, open the file for reading in binary mode
# and use the readinto method of a file, e.g.:
# f = open(filename "rb")
# inode = LFS_Inode()
# f.readinto(inode)

import os
from ctypes import *

class LFS_Checkpoint(Structure):
    _fields_ = [ ("loglen", c_int), ("imapents", c_int * 256) ]

LFS_InodeMapEntry = c_int * 16

class LFS_DirEnt(Structure):
    _fields_ = [ ("name", c_char * 28), ("inum", c_int) ]

class LFS_DirBlock(Structure):
    _fields_ = [ ("entries", LFS_DirEnt * 128) ]

class LFS_Inode(Structure):
    _fields_ = [ ("len", c_int), ("type", c_int), ("blockaddr", c_int * 14) ]

LFS_REGULAR_FILE = 1
LFS_DIRECTORY = 0

# Every method below reports failure by raising this and nothing else. The
# tests check for it by name, so raising some other exception type where a
# failure is expected does not count as detecting the error.
class LFSError(Exception):
    pass

class LFS_Log:
    # Open the log file and define any internal state
    def __init__(self, filename):
        try:
            if os.path.exists(filename):
                self._load(filename)
            else:
                self._create(filename)
        except LFSError:
            raise
        except Exception as e:
            raise LFSError(str(e))

    def _create(self, filename):
        checkpoint_size = sizeof(LFS_Checkpoint)
        try:
            f = open(filename, "w+b")
        except OSError as e:
            raise LFSError(str(e))
        self.f = f

        # loglen tracks the offset where the next append goes. We seek to it
        # explicitly before every write rather than relying on append mode,
        # since later operations (creat/write/unlink) need random-access
        # reads interleaved with appends on this same handle.
        self.loglen = checkpoint_size

        f.seek(self.loglen)
        dirblock_offset = self.loglen
        dirblock = LFS_DirBlock()
        for entry in dirblock.entries:
            entry.inum = -1
        dirblock.entries[0].name = b"."
        dirblock.entries[0].inum = 0
        dirblock.entries[1].name = b".."
        dirblock.entries[1].inum = 0
        f.write(dirblock)
        self.loglen = f.tell()

        f.seek(self.loglen)
        inode_offset = self.loglen
        inode = LFS_Inode()
        inode.len = 4096
        inode.type = LFS_DIRECTORY
        for i in range(14):
            inode.blockaddr[i] = -1
        inode.blockaddr[0] = dirblock_offset
        f.write(inode)
        self.loglen = f.tell()

        f.seek(self.loglen)
        imap_piece_offset = self.loglen
        imap_piece = LFS_InodeMapEntry()
        for i in range(16):
            imap_piece[i] = -1
        imap_piece[0] = inode_offset
        f.write(imap_piece)
        self.loglen = f.tell()

        checkpoint = LFS_Checkpoint()
        checkpoint.loglen = self.loglen
        for i in range(256):
            checkpoint.imapents[i] = -1
        checkpoint.imapents[0] = imap_piece_offset
        f.seek(0)
        f.write(checkpoint)
        f.flush()

        self.checkpoint = checkpoint
        self.imap = [-1] * 4096
        self.imap[0] = inode_offset

    def _load(self, filename):
        checkpoint_size = sizeof(LFS_Checkpoint)
        try:
            f = open(filename, "r+b")
        except OSError as e:
            raise LFSError(str(e))
        self.f = f

        checkpoint = LFS_Checkpoint()
        f.seek(0)
        nread = f.readinto(checkpoint)
        if nread != checkpoint_size:
            raise LFSError("truncated checkpoint region")

        filesize = os.fstat(f.fileno()).st_size
        if checkpoint.loglen < checkpoint_size or checkpoint.loglen > filesize:
            raise LFSError("invalid loglen in checkpoint")

        imap = [-1] * 4096
        piece_size = sizeof(LFS_InodeMapEntry)
        for i in range(256):
            piece_offset = checkpoint.imapents[i]
            if piece_offset == -1:
                continue
            if piece_offset < checkpoint_size or \
               piece_offset + piece_size > checkpoint.loglen:
                raise LFSError("invalid inode map piece offset")
            piece = LFS_InodeMapEntry()
            f.seek(piece_offset)
            nread = f.readinto(piece)
            if nread != piece_size:
                raise LFSError("truncated inode map piece")
            for j in range(16):
                imap[i * 16 + j] = piece[j]

        self.checkpoint = checkpoint
        self.imap = imap
        self.loglen = checkpoint.loglen

    # Flush and close the log file and any other internal state
    def __del__(self):
        # Must raise nothing, even if __init__ failed partway through (in
        # which case self.f may be missing, or present but half-initialized).
        try:
            f = getattr(self, 'f', None)
            if f is not None and not f.closed:
                f.flush()
                os.fsync(f.fileno())
                f.close()
        except Exception:
            pass

    # Validate inum and return its on-disk inode, raising LFSError if inum
    # is out of range or its inode map slot is unused (-1).
    def _resolve_inode(self, inum):
        if inum < 0 or inum >= 4096:
            raise LFSError("inode number out of range")
        offset = self.imap[inum]
        if offset == -1:
            raise LFSError("inode not in use")
        inode = LFS_Inode()
        self.f.seek(offset)
        nread = self.f.readinto(inode)
        if nread != sizeof(LFS_Inode):
            raise LFSError("truncated inode")
        return inode

    # Lookup a name in a directory given by inode number returning an inode
    def lookup(self, pinum, name):
        inode = self._resolve_inode(pinum)
        if inode.type != LFS_DIRECTORY:
            raise LFSError("pinum is not a directory")

        name_bytes = name.encode('utf-8')
        nblocks = inode.len // 4096
        dirblock = LFS_DirBlock()
        for i in range(nblocks):
            block_offset = inode.blockaddr[i]
            self.f.seek(block_offset)
            nread = self.f.readinto(dirblock)
            if nread != sizeof(LFS_DirBlock):
                raise LFSError("truncated directory block")
            for entry in dirblock.entries:
                if entry.inum == -1:
                    continue
                if entry.name == name_bytes:
                    return entry.inum

        raise LFSError("name not found in directory")

    # Stat an inode, returning a tuple of the type and size
    def stat(self, inum):
        inode = self._resolve_inode(inum)
        return (inode.type, inode.len)

    # Write to an inode, throwing an exception on failure. Note that buffer is a 
    # bytes object of length 4096, not a string.
    def write(self, inum, buffer, block):
        raise NotImplementedError()

    # Read from an inode, returning a bytes object of length 4096
    def read(self, inum, block):
        inode = self._resolve_inode(inum)
        if block < 0 or block >= 14:
            raise LFSError("block out of range")
        nblocks = inode.len // 4096
        if block >= nblocks:
            raise LFSError("block at or past end of file")

        block_offset = inode.blockaddr[block]
        if block_offset == -1:
            return bytes(4096)

        self.f.seek(block_offset)
        data = self.f.read(4096)
        if len(data) != 4096:
            raise LFSError("truncated block")
        return data

    # Create a file or directory with a given name in a directory
    def creat(self, pinum, type, name):
        raise NotImplementedError()

    # Remove a file or directory with a given name in a directory
    def unlink(self, pinum, name):
        raise NotImplementedError()
