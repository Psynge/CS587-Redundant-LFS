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

from ctypes import *
import os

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

MAX_INODES = 4096
INODES_PER_FRAGMENT = 16
NUM_FRAGMENTS = MAX_INODES // INODES_PER_FRAGMENT
ENTRIES_PER_DIRBLOCK = 128
MAX_BLOCKS_PER_FILE = 14
BLOCK_SIZE = 4096

# Every method below reports failure by raising this and nothing else. The
# tests check for it by name, so raising some other exception type where a
# failure is expected does not count as detecting the error.
class LFSError(Exception):
    pass

class LFS_Log:
    # Open the log file and define any internal state
    def __init__(self, filename):
        self.f = None
        self.inode_map = [-1] * MAX_INODES
        self.frag_ptrs = [-1] * NUM_FRAGMENTS
        self.loglen = 0

        if os.path.exists(filename):
            try:
                self.f = open(filename, "r+b")
            except OSError as e:
                raise LFSError("could not open %s: %s" % (filename, e))

            filesize = os.path.getsize(filename)
            if filesize < sizeof(LFS_Checkpoint):
                raise LFSError("log file too small to hold a checkpoint")

            cp = LFS_Checkpoint()
            self.f.seek(0)
            self.f.readinto(cp)

            self.loglen = cp.loglen
            if self.loglen < sizeof(LFS_Checkpoint) or self.loglen > filesize:
                raise LFSError("corrupt checkpoint region")

            for k in range(NUM_FRAGMENTS):
                self.frag_ptrs[k] = cp.imapents[k]
                if cp.imapents[k] != -1:
                    frag = LFS_InodeMapEntry()
                    self.f.seek(cp.imapents[k])
                    self.f.readinto(frag)
                    for j in range(INODES_PER_FRAGMENT):
                        self.inode_map[k * INODES_PER_FRAGMENT + j] = frag[j]
        else:
            try:
                self.f = open(filename, "w+b")
            except OSError as e:
                raise LFSError("could not create %s: %s" % (filename, e))
            self._init_fresh_log()

    # Flush and close the log file and any other internal state
    def __del__(self):
        f = getattr(self, "f", None)
        if f is not None and not f.closed:
            f.close()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _init_fresh_log(self):
        cp = LFS_Checkpoint()
        cp.loglen = 0
        for i in range(NUM_FRAGMENTS):
            cp.imapents[i] = -1
        self.f.seek(0)
        self.f.write(bytes(cp))
        self.loglen = sizeof(LFS_Checkpoint)

        rootblock = self._new_dirblock()
        rootblock.entries[0].name = b"."
        rootblock.entries[0].inum = 0
        rootblock.entries[1].name = b".."
        rootblock.entries[1].inum = 0
        addr_block = self._append(rootblock)

        rootinode = LFS_Inode(len=BLOCK_SIZE, type=LFS_DIRECTORY)
        for i in range(MAX_BLOCKS_PER_FILE):
            rootinode.blockaddr[i] = -1
        rootinode.blockaddr[0] = addr_block
        addr_inode = self._append(rootinode)
        self.inode_map[0] = addr_inode

        self._sync_fragments({0})

    def _new_dirblock(self):
        db = LFS_DirBlock()
        for e in db.entries:
            e.inum = -1
        return db

    def _append(self, obj):
        data = obj if isinstance(obj, (bytes, bytearray)) else bytes(obj)
        self.f.seek(self.loglen)
        self.f.write(data)
        addr = self.loglen
        self.loglen += len(data)
        return addr

    def _sync_fragments(self, fragment_indices):
        for k in fragment_indices:
            frag = LFS_InodeMapEntry()
            base = k * INODES_PER_FRAGMENT
            for j in range(INODES_PER_FRAGMENT):
                frag[j] = self.inode_map[base + j]
            addr = self._append(frag)
            self.frag_ptrs[k] = addr
        self._write_checkpoint()

    def _write_checkpoint(self):
        cp = LFS_Checkpoint()
        cp.loglen = self.loglen
        for i in range(NUM_FRAGMENTS):
            cp.imapents[i] = self.frag_ptrs[i]
        self.f.seek(0)
        self.f.write(bytes(cp))
        self.f.flush()
        os.fsync(self.f.fileno())

    def _get_inode(self, inum):
        if inum < 0 or inum >= MAX_INODES:
            raise LFSError("invalid inode number %d" % inum)
        addr = self.inode_map[inum]
        if addr == -1:
            raise LFSError("inode %d is not in use" % inum)
        inode = LFS_Inode()
        self.f.seek(addr)
        self.f.readinto(inode)
        return inode

    def _get_dir_inode(self, inum):
        inode = self._get_inode(inum)
        if inode.type != LFS_DIRECTORY:
            raise LFSError("inode %d is not a directory" % inum)
        return inode

    def _read_dirblock(self, addr):
        block = LFS_DirBlock()
        self.f.seek(addr)
        self.f.readinto(block)
        return block

    def _dir_lookup(self, dirinode, namebytes):
        nblocks = dirinode.len // BLOCK_SIZE
        for b in range(nblocks):
            block = self._read_dirblock(dirinode.blockaddr[b])
            for e in block.entries:
                if e.inum != -1 and bytes(e.name).split(b"\x00")[0] == namebytes:
                    return e.inum
        return None

    def _dir_is_empty(self, dirinode):
        nblocks = dirinode.len // BLOCK_SIZE
        for b in range(nblocks):
            block = self._read_dirblock(dirinode.blockaddr[b])
            for e in block.entries:
                if e.inum == -1:
                    continue
                nm = bytes(e.name).split(b"\x00")[0]
                if nm not in (b".", b".."):
                    return False
        return True

    def _alloc_inode(self):
        for i in range(1, MAX_INODES):
            if self.inode_map[i] == -1:
                return i
        raise LFSError("no free inode")

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    # Lookup a name in a parent inode, returning the inode number
    def lookup(self, pinum, name):
        dirinode = self._get_dir_inode(pinum)
        result = self._dir_lookup(dirinode, name.encode("utf-8"))
        if result is None:
            raise LFSError("name %r not found in directory %d" % (name, pinum))
        return result

    # Stat an inode, returning a tuple of the type and size
    def stat(self, inum):
        inode = self._get_inode(inum)
        return (inode.type, inode.len)

    # Write to an inode, throwing an exception on failure. Note that buffer is a
    # bytes object of length 4096, not a string.
    def write(self, inum, buffer, block):
        inode = self._get_inode(inum)
        if block < 0 or block >= MAX_BLOCKS_PER_FILE:
            raise LFSError("invalid block number %d" % block)
        if inode.type == LFS_DIRECTORY:
            raise LFSError("cannot write directly to a directory")

        addr = self._append(buffer)
        inode.blockaddr[block] = addr
        newlen = (block + 1) * BLOCK_SIZE
        if newlen > inode.len:
            inode.len = newlen

        addr_inode = self._append(inode)
        self.inode_map[inum] = addr_inode
        self._sync_fragments({inum // INODES_PER_FRAGMENT})

    # Read from an inode, returning a bytes object of length 4096
    def read(self, inum, block):
        inode = self._get_inode(inum)
        if block < 0 or block >= MAX_BLOCKS_PER_FILE:
            raise LFSError("invalid block number %d" % block)
        if block * BLOCK_SIZE >= inode.len:
            raise LFSError("block %d is at or past the end of inode %d" % (block, inum))

        addr = inode.blockaddr[block]
        if addr == -1:
            return bytes(BLOCK_SIZE)
        self.f.seek(addr)
        return self.f.read(BLOCK_SIZE)

    # Create a file or directory with a given name in a directory
    def creat(self, pinum, type, name):
        pinode = self._get_dir_inode(pinum)

        namebytes = name.encode("utf-8")
        if len(namebytes) > 27:
            raise LFSError("name %r is too long" % name)

        if self._dir_lookup(pinode, namebytes) is not None:
            return

        nblocks = pinode.len // BLOCK_SIZE
        slot = None
        for b in range(nblocks):
            block = self._read_dirblock(pinode.blockaddr[b])
            for idx in range(ENTRIES_PER_DIRBLOCK):
                if block.entries[idx].inum == -1:
                    slot = (b, idx, block, False)
                    break
            if slot is not None:
                break

        if slot is None:
            if nblocks >= MAX_BLOCKS_PER_FILE:
                raise LFSError("directory %d is full" % pinum)
            slot = (nblocks, 0, self._new_dirblock(), True)

        newinum = self._alloc_inode()

        if type == LFS_DIRECTORY:
            db = self._new_dirblock()
            db.entries[0].name = b"."
            db.entries[0].inum = newinum
            db.entries[1].name = b".."
            db.entries[1].inum = pinum
            addr_block = self._append(db)
            newinode = LFS_Inode(len=BLOCK_SIZE, type=LFS_DIRECTORY)
            for i in range(MAX_BLOCKS_PER_FILE):
                newinode.blockaddr[i] = -1
            newinode.blockaddr[0] = addr_block
        else:
            newinode = LFS_Inode(len=0, type=LFS_REGULAR_FILE)
            for i in range(MAX_BLOCKS_PER_FILE):
                newinode.blockaddr[i] = -1

        addr_newinode = self._append(newinode)
        self.inode_map[newinum] = addr_newinode

        b, idx, block, isnew = slot
        block.entries[idx].name = namebytes
        block.entries[idx].inum = newinum
        addr_block2 = self._append(block)
        pinode.blockaddr[b] = addr_block2
        if isnew:
            pinode.len = (b + 1) * BLOCK_SIZE

        addr_pinode = self._append(pinode)
        self.inode_map[pinum] = addr_pinode

        self._sync_fragments({pinum // INODES_PER_FRAGMENT, newinum // INODES_PER_FRAGMENT})

    # Remove a file or directory with a given name in a directory
    def unlink(self, pinum, name):
        pinode = self._get_dir_inode(pinum)
        namebytes = name.encode("utf-8")

        nblocks = pinode.len // BLOCK_SIZE
        found = None
        for b in range(nblocks):
            block = self._read_dirblock(pinode.blockaddr[b])
            for idx in range(ENTRIES_PER_DIRBLOCK):
                e = block.entries[idx]
                if e.inum != -1 and bytes(e.name).split(b"\x00")[0] == namebytes:
                    found = (b, idx, block)
                    break
            if found is not None:
                break

        if found is None:
            return

        b, idx, block = found
        target_inum = block.entries[idx].inum
        target_inode = self._get_inode(target_inum)

        if target_inode.type == LFS_DIRECTORY and not self._dir_is_empty(target_inode):
            raise LFSError("directory %d is not empty" % target_inum)

        block.entries[idx].inum = -1
        addr_block = self._append(block)
        pinode.blockaddr[b] = addr_block

        self.inode_map[target_inum] = -1

        addr_pinode = self._append(pinode)
        self.inode_map[pinum] = addr_pinode

        self._sync_fragments({pinum // INODES_PER_FRAGMENT, target_inum // INODES_PER_FRAGMENT})
