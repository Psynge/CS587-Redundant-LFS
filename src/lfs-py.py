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

    # Append a ctypes structure to the end of the log and return the offset
    # it was written at. Does not flush; callers flush once after they've
    # finished a whole operation (checkpoint write included).
    def _append(self, struct):
        offset = self.loglen
        self.f.seek(offset)
        self.f.write(struct)
        self.loglen = self.f.tell()
        return offset

    # Append fresh inode-map pieces covering the given inode numbers (built
    # from the current in-memory self.imap), update the checkpoint to point
    # at them and to the new log end, and flush everything to disk.
    def _commit_imap(self, changed_inums):
        piece_indices = sorted(set(inum // 16 for inum in changed_inums))
        for piece_idx in piece_indices:
            piece = LFS_InodeMapEntry()
            base = piece_idx * 16
            for j in range(16):
                piece[j] = self.imap[base + j]
            piece_offset = self._append(piece)
            self.checkpoint.imapents[piece_idx] = piece_offset

        self.checkpoint.loglen = self.loglen
        self.f.seek(0)
        self.f.write(self.checkpoint)
        self.f.flush()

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
        inode = self._resolve_inode(inum)
        if inode.type != LFS_REGULAR_FILE:
            raise LFSError("inum is not a regular file")
        if block < 0 or block >= 14:
            raise LFSError("block out of range")
        if not isinstance(buffer, bytes) or len(buffer) != 4096:
            raise LFSError("buffer must be a bytes object of length 4096")

        block_offset = self._append(buffer)

        new_inode = LFS_Inode()
        new_inode.type = LFS_REGULAR_FILE
        new_inode.len = max(inode.len, (block + 1) * 4096)
        for i in range(14):
            new_inode.blockaddr[i] = inode.blockaddr[i]
        new_inode.blockaddr[block] = block_offset
        new_inode_offset = self._append(new_inode)

        self.imap[inum] = new_inode_offset
        self._commit_imap([inum])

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
        pinum_inode = self._resolve_inode(pinum)
        if pinum_inode.type != LFS_DIRECTORY:
            raise LFSError("pinum is not a directory")

        name_bytes = name.encode('utf-8')
        if len(name_bytes) > 27:
            raise LFSError("name too long")

        nblocks = pinum_inode.len // 4096
        dirblock = LFS_DirBlock()

        # Idempotency: an existing entry of this name succeeds and changes
        # nothing, whatever type was asked for.
        for i in range(nblocks):
            self.f.seek(pinum_inode.blockaddr[i])
            nread = self.f.readinto(dirblock)
            if nread != sizeof(LFS_DirBlock):
                raise LFSError("truncated directory block")
            for entry in dirblock.entries:
                if entry.inum != -1 and entry.name == name_bytes:
                    return

        # Find a free inode number.
        new_inum = -1
        for i in range(4096):
            if self.imap[i] == -1:
                new_inum = i
                break
        if new_inum == -1:
            raise LFSError("no inode is free")

        # Find a free slot in an existing block, re-reading each block since
        # the scan above left dirblock holding the last block it read.
        free_block_index = -1
        free_entry_index = -1
        for i in range(nblocks):
            self.f.seek(pinum_inode.blockaddr[i])
            self.f.readinto(dirblock)
            for j in range(128):
                if dirblock.entries[j].inum == -1:
                    free_block_index = i
                    free_entry_index = j
                    break
            if free_block_index != -1:
                break

        new_blockaddr = list(pinum_inode.blockaddr)
        if free_block_index != -1:
            # dirblock already holds the block with the free slot.
            dirblock.entries[free_entry_index].name = name_bytes
            dirblock.entries[free_entry_index].inum = new_inum
            new_block_offset = self._append(dirblock)
            new_blockaddr[free_block_index] = new_block_offset
            new_len = pinum_inode.len
        else:
            if nblocks >= 14:
                raise LFSError("pinum is full")
            newblock = LFS_DirBlock()
            for entry in newblock.entries:
                entry.inum = -1
            newblock.entries[0].name = name_bytes
            newblock.entries[0].inum = new_inum
            new_block_offset = self._append(newblock)
            new_blockaddr[nblocks] = new_block_offset
            new_len = pinum_inode.len + 4096

        # A new directory child gets its own block holding '.' and '..'.
        if type == LFS_DIRECTORY:
            childblock = LFS_DirBlock()
            for entry in childblock.entries:
                entry.inum = -1
            childblock.entries[0].name = b"."
            childblock.entries[0].inum = new_inum
            childblock.entries[1].name = b".."
            childblock.entries[1].inum = pinum
            childblock_offset = self._append(childblock)

            new_inode = LFS_Inode()
            new_inode.len = 4096
            new_inode.type = LFS_DIRECTORY
            for i in range(14):
                new_inode.blockaddr[i] = -1
            new_inode.blockaddr[0] = childblock_offset
        else:
            new_inode = LFS_Inode()
            new_inode.len = 0
            new_inode.type = LFS_REGULAR_FILE
            for i in range(14):
                new_inode.blockaddr[i] = -1

        new_inode_offset = self._append(new_inode)

        # The parent directory's set of block pointers changed, so its inode
        # always moves to a new log offset, never overwritten in place.
        new_pinum_inode = LFS_Inode()
        new_pinum_inode.len = new_len
        new_pinum_inode.type = LFS_DIRECTORY
        for i in range(14):
            new_pinum_inode.blockaddr[i] = new_blockaddr[i]
        new_pinum_offset = self._append(new_pinum_inode)

        self.imap[new_inum] = new_inode_offset
        self.imap[pinum] = new_pinum_offset
        self._commit_imap([new_inum, pinum])

    # Remove a file or directory with a given name in a directory
    def unlink(self, pinum, name):
        pinum_inode = self._resolve_inode(pinum)
        if pinum_inode.type != LFS_DIRECTORY:
            raise LFSError("pinum is not a directory")

        name_bytes = name.encode('utf-8')
        nblocks = pinum_inode.len // 4096
        dirblock = LFS_DirBlock()

        found_block_index = -1
        found_entry_index = -1
        found_inum = -1
        for i in range(nblocks):
            self.f.seek(pinum_inode.blockaddr[i])
            nread = self.f.readinto(dirblock)
            if nread != sizeof(LFS_DirBlock):
                raise LFSError("truncated directory block")
            for j in range(128):
                entry = dirblock.entries[j]
                if entry.inum != -1 and entry.name == name_bytes:
                    found_block_index = i
                    found_entry_index = j
                    found_inum = entry.inum
                    break
            if found_block_index != -1:
                break

        # Idempotency: a name that isn't there succeeds and changes nothing.
        if found_block_index == -1:
            return

        # If the child is a directory, it must be empty (only '.' and '..')
        # before any append happens.
        child_inode = self._resolve_inode(found_inum)
        if child_inode.type == LFS_DIRECTORY:
            child_nblocks = child_inode.len // 4096
            childblock = LFS_DirBlock()
            num_entries = 0
            for i in range(child_nblocks):
                self.f.seek(child_inode.blockaddr[i])
                nread = self.f.readinto(childblock)
                if nread != sizeof(LFS_DirBlock):
                    raise LFSError("truncated directory block")
                for entry in childblock.entries:
                    if entry.inum != -1:
                        num_entries += 1
            if num_entries > 2:
                raise LFSError("directory is not empty")

        # dirblock still holds the block with the matching entry; clear it
        # and append the modified copy, never overwriting in place.
        dirblock.entries[found_entry_index].inum = -1
        dirblock.entries[found_entry_index].name = b""
        new_block_offset = self._append(dirblock)

        new_pinum_inode = LFS_Inode()
        new_pinum_inode.type = LFS_DIRECTORY
        new_pinum_inode.len = pinum_inode.len
        for i in range(14):
            new_pinum_inode.blockaddr[i] = pinum_inode.blockaddr[i]
        new_pinum_inode.blockaddr[found_block_index] = new_block_offset
        new_pinum_offset = self._append(new_pinum_inode)

        self.imap[pinum] = new_pinum_offset
        self.imap[found_inum] = -1
        self._commit_imap([pinum, found_inum])
