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
import shutil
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

# Sentinel distinguishing "backup not given" (derive filename + ".mirror")
# from an explicit backup=None (disable mirroring, single-file behavior).
_DEFAULT_BACKUP = object()

_MODULE_FILES_SIZE = 4096

# A file-like object, backed by one N.log/N.twin.log pair per 4096-byte
# module, that presents the same seek/readinto/read/write/flush/truncate
# surface as a plain flat file so every existing call site in LFS_Log (which
# only knows the flat-file layout) can run unchanged against the module-files
# backend. Offsets passed in are plain byte offsets, exactly like Slice B's;
# this class is the only place that translates them into (module number,
# offset within module).
#
# Module 0 (the checkpoint) has no twin: it's small, rewritten in place every
# commit, and losing it is handled the same way a torn checkpoint always was.
# Every other module is written as a primary/twin pair, primary first.
class _ModuleFileIO:
    def __init__(self, folder, repair="none", trace=None):
        self.folder = folder
        self.pos = 0
        self.served_from_twin = set()
        self.repair = repair
        self.pending_repairs = set()
        self.repairs_done = 0
        # Optional callable(line: str) for a human-readable trace of every
        # module access; None (the default) costs nothing beyond the attr
        # lookup and an `if`. LFS_Log sets self.label to a region name (CP,
        # IM, INODE, DIR, DATA) before each call so lines read "read DATA
        # M5 primary ok" rather than needing the caller threaded through.
        self.trace = trace
        self.label = "DATA"

        # Discover how many modules already exist (reopening an existing
        # image), so loglen starts correct without needing the checkpoint
        # read first. A fresh folder has nothing yet, so loglen stays 0
        # until the caller extends it.
        highest = -1
        for entry in os.listdir(folder):
            name, dot, rest = entry.partition(".")
            if dot and rest in ("log", "twin.log") and name.isdigit():
                highest = max(highest, int(name))
        self.loglen = (highest + 1) * _MODULE_FILES_SIZE

    def _paths(self, n):
        base = os.path.join(self.folder, "{0}.log".format(n))
        if n == 0:
            return base, None
        return base, os.path.join(self.folder, "{0}.twin.log".format(n))

    def inject_failure(self, n, which="primary"):
        primary, twin = self._paths(n)
        targets = []
        if which in ("primary", "both"):
            targets.append(primary)
        if which in ("twin", "both") and twin is not None:
            targets.append(twin)
        for path in targets:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass

    def _try_read(self, path):
        try:
            with open(path, "rb") as f:
                data = f.read()
            if len(data) == _MODULE_FILES_SIZE:
                return data
        except OSError:
            pass
        return None

    def _twin_size_ok(self, path):
        try:
            return os.stat(path).st_size == _MODULE_FILES_SIZE
        except OSError:
            return False

    def _write_copy(self, n, which, data):
        primary, twin = self._paths(n)
        path = primary if which == "primary" else twin
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError as e:
            raise LFSError(str(e))

    def _emit(self, line):
        if self.trace is not None:
            self.trace(line)

    # Act on a copy found missing/wrong-size, per self.repair: "eager"
    # rewrites it immediately from the good bytes; "deferred" just records
    # the module number for LFS_Log to flush later; "none" does nothing.
    # Returns the outcome word used in the trace line.
    def _handle_bad_copy(self, n, which, good_data):
        if self.repair == "eager":
            self._write_copy(n, which, good_data)
            self.repairs_done += 1
            return "repaired"
        elif self.repair == "deferred":
            self.pending_repairs.add(n)
            return "queued"
        return "not repaired"

    # Read exactly _MODULE_FILES_SIZE bytes for module n, falling back to its
    # twin if the primary is missing, unreadable, or the wrong size. Raises
    # LFSError if neither copy is usable. Whichever copy serves the read, the
    # other copy is also checked (by size only, so a good read never pays for
    # reading both files) and repaired per self.repair if it's bad.
    def _read_module(self, n):
        primary, twin = self._paths(n)

        data = self._try_read(primary)
        if data is not None:
            if twin is not None and not self._twin_size_ok(twin):
                outcome = self._handle_bad_copy(n, "twin", data)
                self._emit("read {0} M{1} primary ok (twin missing) -> {2}"
                           .format(self.label, n, outcome))
            else:
                self._emit("read {0} M{1} primary ok".format(self.label, n))
            return data

        if twin is not None:
            data = self._try_read(twin)
            if data is not None:
                self.served_from_twin.add(n)
                outcome = self._handle_bad_copy(n, "primary", data)
                self._emit("read {0} M{1} twin (primary missing) -> {2}"
                           .format(self.label, n, outcome))
                return data

        self._emit("read {0} M{1} FAILED (primary and twin unreadable)"
                   .format(self.label, n))
        raise LFSError("module {0} unreadable in primary and twin".format(n))

    # Rewrite every module in the pending set from whichever copy is
    # currently good, then clear the set. Called by LFS_Log at the end of
    # every public method when self.repair == "deferred".
    def run_pending_repairs(self):
        pending = self.pending_repairs
        self.pending_repairs = set()
        for n in pending:
            primary, twin = self._paths(n)
            primary_data = self._try_read(primary)
            twin_data = self._try_read(twin) if twin is not None else None
            if primary_data is not None and twin_data is None and twin is not None:
                self._write_copy(n, "twin", primary_data)
                self.repairs_done += 1
                self._emit("repair M{0} twin <- primary".format(n))
            elif twin_data is not None and primary_data is None:
                self._write_copy(n, "primary", twin_data)
                self.repairs_done += 1
                self._emit("repair M{0} primary <- twin".format(n))

    # Write exactly _MODULE_FILES_SIZE bytes of data for module n to its
    # primary, then its twin (if any).
    def _write_module(self, n, data):
        assert len(data) == _MODULE_FILES_SIZE
        primary, twin = self._paths(n)
        try:
            with open(primary, "wb") as f:
                f.write(data)
        except OSError as e:
            raise LFSError(str(e))
        self._emit("write {0} M{1} primary ok".format(self.label, n))
        if twin is not None:
            try:
                with open(twin, "wb") as f:
                    f.write(data)
            except OSError as e:
                raise LFSError(str(e))
            self._emit("write {0} M{1} twin ok".format(self.label, n))

    def seek(self, offset, whence=0):
        if whence == 0:
            self.pos = offset
        elif whence == 1:
            self.pos += offset
        elif whence == 2:
            self.pos = self.loglen + offset
        else:
            raise ValueError("unsupported whence")
        return self.pos

    def tell(self):
        return self.pos

    # Extend the log to size bytes. Only used to zero-pad the tail of a
    # module whose actual bytes a preceding write() didn't reach (write()
    # itself always zero-fills a module it touches for the first time), so
    # this must not blindly re-zero a module that write() just populated:
    # it only creates modules that don't exist on disk yet.
    def truncate(self, size):
        old_modules = self.loglen // _MODULE_FILES_SIZE
        new_modules = size // _MODULE_FILES_SIZE
        for n in range(old_modules, new_modules):
            primary, _ = self._paths(n)
            if not os.path.exists(primary):
                self._write_module(n, bytes(_MODULE_FILES_SIZE))
        self.loglen = max(self.loglen, size)

    def flush(self):
        pass

    # Every module write already opens, writes, and closes its own file, so
    # there's no held descriptor to fsync or close; these exist only so
    # LFS_Log.__del__'s generic flush/fsync/close sequence (written for a
    # plain flat file) doesn't need a module-files special case.
    @property
    def closed(self):
        return False

    def close(self):
        pass

    def fileno(self):
        raise OSError("_ModuleFileIO has no file descriptor")

    def read(self, nbytes):
        data = self._read_range(self.pos, nbytes)
        self.pos += len(data)
        return data

    def readinto(self, struct):
        nbytes = sizeof(struct) if not isinstance(struct, (bytes, bytearray)) else len(struct)
        data = self._read_range(self.pos, nbytes)
        memmove(addressof(struct), data, len(data))
        self.pos += len(data)
        return len(data)

    def _read_range(self, offset, nbytes):
        if offset + nbytes > self.loglen:
            nbytes = max(0, self.loglen - offset)
        chunks = []
        remaining = nbytes
        pos = offset
        while remaining > 0:
            n = pos // _MODULE_FILES_SIZE
            within = pos % _MODULE_FILES_SIZE
            module_data = self._read_module(n)
            take = min(remaining, _MODULE_FILES_SIZE - within)
            chunks.append(module_data[within:within + take])
            pos += take
            remaining -= take
        return b"".join(chunks)

    # Writes may be partial and may cross module boundaries, so each
    # affected module is read-modify-written in full: read the existing
    # 4096 bytes (or start from zero, past the current log end), splice in
    # the new bytes at the right offset, and write the whole module back out
    # so every N.log/N.twin.log stays exactly 4096 bytes.
    def write(self, data):
        buf = bytes(data)

        offset = self.pos
        pos = offset
        remaining = buf
        while remaining:
            n = pos // _MODULE_FILES_SIZE
            within = pos % _MODULE_FILES_SIZE
            take = min(len(remaining), _MODULE_FILES_SIZE - within)

            if n * _MODULE_FILES_SIZE < self.loglen:
                module_data = bytearray(self._read_module(n))
            else:
                module_data = bytearray(_MODULE_FILES_SIZE)

            module_data[within:within + take] = remaining[:take]
            self._write_module(n, bytes(module_data))

            pos += take
            remaining = remaining[take:]

        self.pos = offset + len(buf)
        if self.pos > self.loglen:
            self.loglen = self.pos
        return len(buf)

class LFS_Log:
    # Open the log file and define any internal state. By default a second,
    # mirrored copy of the log is kept at filename + ".mirror"; pass an
    # explicit path to use a different one, or backup=None to disable
    # mirroring and get the original single-file behavior.
    #
    # module_size, when nonzero, rounds every appended record up to the next
    # multiple of module_size, zero-padding the rest of its module; 0 (the
    # default) keeps the original byte-packed layout. It is a per-session
    # setting, not stored on disk: module_size=None (the default) reads it
    # from LFS_MODULE_SIZE instead, defaulting to 0, so unmodified callers
    # can be run in either mode via the environment. Reopening a log created
    # in one mode with a different module_size is the caller's mistake to
    # avoid; nothing here records or checks which mode built the file.
    def __init__(self, filename, backup=_DEFAULT_BACKUP, module_size=None,
                 module_files=False, repair=None, trace=None):
        if not module_files and os.environ.get("LFS_MODULE_FILES") == "1":
            module_files = True
        self.module_files = module_files
        # Optional callable(line: str), forwarded to _ModuleFileIO for
        # per-module-access lines; LFS_Log itself also calls it with one
        # high-level line per public method. None (the default) disables
        # tracing entirely and changes no behavior.
        self.trace = trace

        if repair is None:
            repair = os.environ.get("LFS_REPAIR", "none")
        if repair not in ("none", "eager", "deferred"):
            raise LFSError("invalid repair mode: " + repr(repair))
        self.repair = repair

        if self.module_files:
            # The twin pairing lives inside the module-files backend itself
            # (one twin per module), so the whole-file .mirror mechanism is
            # not used in this mode.
            backup = None
            module_size = _MODULE_FILES_SIZE

        if backup is _DEFAULT_BACKUP:
            backup = filename + ".mirror"
        self.backup_filename = backup
        if module_size is None:
            module_size = int(os.environ.get("LFS_MODULE_SIZE", 0))
        self.module_size = module_size
        self.modules_folder = filename + ".modules"
        try:
            if os.path.exists(filename):
                self._load(filename)
            else:
                self._create(filename)
        except LFSError:
            raise
        except Exception as e:
            raise LFSError(str(e))

    # Delete the module-files folder (if present) and recreate it empty,
    # then drop a tiny marker file at filename so unmodified tests that only
    # know to remove that one path (not the folder) still see a fresh image
    # on their next os.path.exists() check.
    def _reset_modules_folder(self, filename):
        shutil.rmtree(self.modules_folder, ignore_errors=True)
        os.makedirs(self.modules_folder)
        with open(filename, "wb") as f:
            f.write(b"LFS module-files marker; real data is in the folder.\n")

    def inject_failure(self, n, which="primary"):
        if not self.module_files:
            raise LFSError("inject_failure requires module_files mode")
        self.f.inject_failure(n, which)

    @property
    def repairs_done(self):
        if not self.module_files:
            return 0
        return self.f.repairs_done

    # Flush any repairs _ModuleFileIO queued up while servicing the call just
    # made (reads from a good copy that found the other copy bad). A no-op
    # outside module_files + repair="deferred". Called from a finally block
    # in every public method so it still runs when that method raised.
    def _run_deferred_repairs(self):
        if self.module_files and self.repair == "deferred":
            self.f.run_pending_repairs()

    # Set the region label _ModuleFileIO attaches to its next trace lines
    # (CP, IM, INODE, DIR, DATA). A no-op outside module_files mode.
    def _set_label(self, label):
        if self.module_files:
            self.f.label = label

    # Emit one high-level trace line for the step about to run. A no-op
    # when no trace callback was given.
    def _trace_step(self, line):
        if self.trace is not None:
            self.trace(line)

    def _create(self, filename):
        checkpoint_size = sizeof(LFS_Checkpoint)

        if self.module_files:
            self._reset_modules_folder(filename)
            self.f = _ModuleFileIO(self.modules_folder, repair=self.repair,
                                    trace=self.trace)
            self.fb = None
        else:
            try:
                f = open(filename, "w+b")
            except OSError as e:
                raise LFSError(str(e))
            self.f = f

            # A stale backup from a prior, since-deleted primary must not
            # survive into the new log, so it is truncated and rebuilt from
            # scratch along with the primary.
            self.fb = None
            if self.backup_filename is not None:
                try:
                    self.fb = open(self.backup_filename, "w+b")
                except OSError as e:
                    raise LFSError(str(e))

        # loglen tracks the offset where the next append goes. We seek to it
        # explicitly before every write rather than relying on append mode,
        # since later operations (creat/write/unlink) need random-access
        # reads interleaved with appends on this same handle. In module mode
        # the checkpoint region itself occupies all of module 0; extend now
        # so that module is zero-padded even before the checkpoint itself is
        # written (at the end, once its contents are known).
        self.loglen = self._module_round(checkpoint_size)
        self._set_label("CP")
        self._extend_mirrored(self.loglen)

        self._set_label("DIR")
        dirblock = LFS_DirBlock()
        for entry in dirblock.entries:
            entry.inum = -1
        dirblock.entries[0].name = b"."
        dirblock.entries[0].inum = 0
        dirblock.entries[1].name = b".."
        dirblock.entries[1].inum = 0
        dirblock_offset = self._append(dirblock)

        self._set_label("INODE")
        inode = LFS_Inode()
        inode.len = 4096
        inode.type = LFS_DIRECTORY
        for i in range(14):
            inode.blockaddr[i] = -1
        inode.blockaddr[0] = dirblock_offset
        inode_offset = self._append(inode)

        self._set_label("IM")
        imap_piece = LFS_InodeMapEntry()
        for i in range(16):
            imap_piece[i] = -1
        imap_piece[0] = inode_offset
        imap_piece_offset = self._append(imap_piece)

        self._set_label("CP")
        checkpoint = LFS_Checkpoint()
        checkpoint.loglen = self.loglen
        for i in range(256):
            checkpoint.imapents[i] = -1
        checkpoint.imapents[0] = imap_piece_offset
        self._write_mirrored(0, checkpoint)
        self._flush_mirrored()

        self.checkpoint = checkpoint
        self.imap = [-1] * 4096
        self.imap[0] = inode_offset

    def _load(self, filename):
        checkpoint_size = sizeof(LFS_Checkpoint)

        if self.module_files:
            if not os.path.isdir(self.modules_folder):
                raise LFSError("module-files folder missing: " +
                                self.modules_folder)
            f = _ModuleFileIO(self.modules_folder, repair=self.repair,
                              trace=self.trace)
        else:
            try:
                f = open(filename, "r+b")
            except OSError as e:
                raise LFSError(str(e))
        self.f = f
        self._set_label("CP")

        checkpoint = LFS_Checkpoint()
        f.seek(0)
        nread = f.readinto(checkpoint)
        if nread != checkpoint_size:
            raise LFSError("truncated checkpoint region")

        if self.module_files:
            filesize = f.loglen
        else:
            filesize = os.fstat(f.fileno()).st_size
        if checkpoint.loglen < checkpoint_size or checkpoint.loglen > filesize:
            raise LFSError("invalid loglen in checkpoint")
        if self.module_size != 0 and checkpoint.loglen % self.module_size != 0:
            raise LFSError("loglen is not a multiple of module_size")

        imap = [-1] * 4096
        piece_size = sizeof(LFS_InodeMapEntry)
        self._set_label("IM")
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

        # The primary is valid; if its backup is missing (never created, or
        # lost since), rebuild it by copying the primary wholesale rather
        # than trying to detect or repair a partial/corrupt one.
        self.fb = None
        if self.backup_filename is not None:
            try:
                self.fb = open(self.backup_filename, "w+b")
                f.seek(0)
                while True:
                    chunk = f.read(1 << 20)
                    if not chunk:
                        break
                    self.fb.write(chunk)
                self.fb.flush()
            except OSError as e:
                raise LFSError(str(e))

    # Flush and close the log file(s) and any other internal state
    def __del__(self):
        # Must raise nothing, even if __init__ failed partway through (in
        # which case self.f/self.fb may be missing, or present but
        # half-initialized).
        for attr in ('f', 'fb'):
            try:
                f = getattr(self, attr, None)
                if f is not None and not f.closed:
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                    f.close()
            except Exception:
                pass

    # Write struct at offset in the primary, then in the backup (if any), in
    # that order. A failed write to either file is a failure of the whole
    # operation.
    def _write_mirrored(self, offset, struct):
        try:
            self.f.seek(offset)
            self.f.write(struct)
        except OSError as e:
            raise LFSError(str(e))
        if self.fb is not None:
            try:
                self.fb.seek(offset)
                self.fb.write(struct)
            except OSError as e:
                raise LFSError(str(e))

    # Round nbytes up to the next multiple of self.module_size, or return it
    # unchanged when module_size is 0 (the original byte-packed layout).
    def _module_round(self, nbytes):
        if self.module_size == 0:
            return nbytes
        return ((nbytes + self.module_size - 1) // self.module_size) * self.module_size

    # Grow the primary and backup (if any) to at least size bytes, zero
    # filling the new region. loglen only ever grows, so this never shrinks
    # either file. Used to zero-pad the tail of a module that a record's
    # actual bytes didn't reach.
    def _extend_mirrored(self, size):
        try:
            self.f.truncate(size)
        except OSError as e:
            raise LFSError(str(e))
        if self.fb is not None:
            try:
                self.fb.truncate(size)
            except OSError as e:
                raise LFSError(str(e))

    def _flush_mirrored(self):
        try:
            self.f.flush()
        except OSError as e:
            raise LFSError(str(e))
        if self.fb is not None:
            try:
                self.fb.flush()
            except OSError as e:
                raise LFSError(str(e))

    # Append a ctypes structure (or a raw bytes buffer, as write() passes)
    # to the end of the log, primary and backup alike, and return the
    # offset it was written at. In module mode the record's module is
    # zero-padded out to the next module boundary. Does not flush; callers
    # flush once after they've finished a whole operation (checkpoint write
    # included).
    def _append(self, struct):
        offset = self.loglen
        self._write_mirrored(offset, struct)
        length = len(struct) if isinstance(struct, (bytes, bytearray)) else sizeof(struct)
        self.loglen = offset + self._module_round(length)
        if self.loglen > offset + length:
            self._extend_mirrored(self.loglen)
        return offset

    # Append fresh inode-map pieces covering the given inode numbers (built
    # from the current in-memory self.imap), update the checkpoint to point
    # at them and to the new log end, and flush everything to disk.
    def _commit_imap(self, changed_inums):
        self._set_label("IM")
        piece_indices = sorted(set(inum // 16 for inum in changed_inums))
        for piece_idx in piece_indices:
            piece = LFS_InodeMapEntry()
            base = piece_idx * 16
            for j in range(16):
                piece[j] = self.imap[base + j]
            piece_offset = self._append(piece)
            self.checkpoint.imapents[piece_idx] = piece_offset

        self.checkpoint.loglen = self.loglen
        self._set_label("CP")
        self._write_mirrored(0, self.checkpoint)
        self._flush_mirrored()

    # Validate inum and return its on-disk inode, raising LFSError if inum
    # is out of range or its inode map slot is unused (-1).
    def _resolve_inode(self, inum):
        if inum < 0 or inum >= 4096:
            raise LFSError("inode number out of range")
        offset = self.imap[inum]
        if offset == -1:
            raise LFSError("inode not in use")
        self._set_label("INODE")
        inode = LFS_Inode()
        self.f.seek(offset)
        nread = self.f.readinto(inode)
        if nread != sizeof(LFS_Inode):
            raise LFSError("truncated inode")
        return inode

    # Lookup a name in a directory given by inode number returning an inode
    def lookup(self, pinum, name):
        try:
            self._trace_step("lookup: '{0}' in dir inode {1}".format(name, pinum))
            inode = self._resolve_inode(pinum)
            if inode.type != LFS_DIRECTORY:
                raise LFSError("pinum is not a directory")

            name_bytes = name.encode('utf-8')
            nblocks = inode.len // 4096
            dirblock = LFS_DirBlock()
            self._set_label("DIR")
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
        finally:
            self._run_deferred_repairs()

    # Stat an inode, returning a tuple of the type and size
    def stat(self, inum):
        try:
            self._trace_step("stat: inode {0}".format(inum))
            inode = self._resolve_inode(inum)
            return (inode.type, inode.len)
        finally:
            self._run_deferred_repairs()

    # Write to an inode, throwing an exception on failure. Note that buffer is a
    # bytes object of length 4096, not a string.
    def write(self, inum, buffer, block):
        try:
            self._trace_step("write: inode {0} block {1}".format(inum, block))
            inode = self._resolve_inode(inum)
            if inode.type != LFS_REGULAR_FILE:
                raise LFSError("inum is not a regular file")
            if block < 0 or block >= 14:
                raise LFSError("block out of range")
            if not isinstance(buffer, bytes) or len(buffer) != 4096:
                raise LFSError("buffer must be a bytes object of length 4096")

            self._set_label("DATA")
            block_offset = self._append(buffer)

            self._set_label("INODE")
            new_inode = LFS_Inode()
            new_inode.type = LFS_REGULAR_FILE
            new_inode.len = max(inode.len, (block + 1) * 4096)
            for i in range(14):
                new_inode.blockaddr[i] = inode.blockaddr[i]
            new_inode.blockaddr[block] = block_offset
            new_inode_offset = self._append(new_inode)

            self.imap[inum] = new_inode_offset
            self._commit_imap([inum])
        finally:
            self._run_deferred_repairs()

    # Read from an inode, returning a bytes object of length 4096
    def read(self, inum, block):
        try:
            self._trace_step("read: inode {0} block {1}".format(inum, block))
            inode = self._resolve_inode(inum)
            if block < 0 or block >= 14:
                raise LFSError("block out of range")
            nblocks = inode.len // 4096
            if block >= nblocks:
                raise LFSError("block at or past end of file")

            block_offset = inode.blockaddr[block]
            if block_offset == -1:
                return bytes(4096)

            self._set_label("DATA")
            self.f.seek(block_offset)
            data = self.f.read(4096)
            if len(data) != 4096:
                raise LFSError("truncated block")
            return data
        finally:
            self._run_deferred_repairs()

    # Create a file or directory with a given name in a directory
    def creat(self, pinum, type, name):
        try:
            self._trace_step("creat: '{0}' type {1} in dir inode {2}"
                             .format(name, type, pinum))
            pinum_inode = self._resolve_inode(pinum)
            if pinum_inode.type != LFS_DIRECTORY:
                raise LFSError("pinum is not a directory")

            name_bytes = name.encode('utf-8')
            if len(name_bytes) > 27:
                raise LFSError("name too long")

            nblocks = pinum_inode.len // 4096
            dirblock = LFS_DirBlock()
            self._set_label("DIR")

            # Idempotency: an existing entry of this name succeeds and
            # changes nothing, whatever type was asked for.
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

            # Find a free slot in an existing block, re-reading each block
            # since the scan above left dirblock holding the last block it
            # read.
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

            self._set_label("INODE")
            new_inode_offset = self._append(new_inode)

            # The parent directory's set of block pointers changed, so its
            # inode always moves to a new log offset, never overwritten in
            # place.
            new_pinum_inode = LFS_Inode()
            new_pinum_inode.len = new_len
            new_pinum_inode.type = LFS_DIRECTORY
            for i in range(14):
                new_pinum_inode.blockaddr[i] = new_blockaddr[i]
            new_pinum_offset = self._append(new_pinum_inode)

            self.imap[new_inum] = new_inode_offset
            self.imap[pinum] = new_pinum_offset
            self._commit_imap([new_inum, pinum])
        finally:
            self._run_deferred_repairs()

    # Remove a file or directory with a given name in a directory
    def unlink(self, pinum, name):
        try:
            self._trace_step("unlink: '{0}' in dir inode {1}".format(name, pinum))
            pinum_inode = self._resolve_inode(pinum)
            if pinum_inode.type != LFS_DIRECTORY:
                raise LFSError("pinum is not a directory")

            name_bytes = name.encode('utf-8')
            nblocks = pinum_inode.len // 4096
            dirblock = LFS_DirBlock()
            self._set_label("DIR")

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

            # Idempotency: a name that isn't there succeeds and changes
            # nothing.
            if found_block_index == -1:
                return

            # If the child is a directory, it must be empty (only '.' and
            # '..') before any append happens.
            child_inode = self._resolve_inode(found_inum)
            if child_inode.type == LFS_DIRECTORY:
                self._set_label("DIR")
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

            # dirblock still holds the block with the matching entry; clear
            # it and append the modified copy, never overwriting in place.
            self._set_label("DIR")
            dirblock.entries[found_entry_index].inum = -1
            dirblock.entries[found_entry_index].name = b""
            new_block_offset = self._append(dirblock)

            self._set_label("INODE")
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
        finally:
            self._run_deferred_repairs()
