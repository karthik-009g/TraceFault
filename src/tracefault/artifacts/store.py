"""Bounded local filesystem CAS. Storage root is trusted, private and service-owned."""
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
from uuid import UUID

MAX_BYTES=16*1024*1024
HEX=re.compile(r"^[0-9a-f]{64}$")
class ArtifactError(RuntimeError): pass

def _size(size):
    if type(size) is not int or not 0<=size<=MAX_BYTES:
        raise ArtifactError("invalid artifact size")

def _fsync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)

class FileStore:
    def __init__(self,root):
        self.root=Path(root).absolute()
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self._directory(self.root)
        if self.root.resolve()!=self.root:
            raise ArtifactError("storage root must not traverse symbolic links")
    @staticmethod
    def _directory(path):
        path.mkdir(mode=0o700,exist_ok=True)
        if not stat.S_ISDIR(path.lstat().st_mode) or path.stat().st_mode&0o077:
            raise ArtifactError("storage directory must be private")
    def _path(self,project,digest):
        if not isinstance(project,UUID) or not isinstance(digest,str) or not HEX.fullmatch(digest):
            raise ArtifactError("invalid artifact identity")
        directory=self.root/project.hex
        self._directory(directory)
        return directory/digest
    def read(self,project,digest,size):
        _size(size)
        path=self._path(project,digest)
        try:
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,"rb") as f:
                info=os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size!=size or info.st_mode&0o222:
                    raise ArtifactError("artifact size/type/mode mismatch")
                data=f.read(size+1)
        except OSError as exc:
            raise ArtifactError("artifact unavailable") from exc
        if len(data)!=size or hashlib.sha256(data).hexdigest()!=digest:
            raise ArtifactError("artifact integrity mismatch")
        return data
    def put(self,project,digest,size,chunks):
        _size(size)
        path=self._path(project,digest)
        fd,temp=tempfile.mkstemp(prefix=".upload-",dir=path.parent)
        h=hashlib.sha256()
        written=0
        try:
            with os.fdopen(fd,"wb") as f:
                for chunk in chunks:
                    if type(chunk) is not bytes:
                        raise ArtifactError("upload chunks must be bytes")
                    written+=len(chunk)
                    if written>size: raise ArtifactError("upload exceeds declared size")
                    h.update(chunk);f.write(chunk)
                if written!=size or h.hexdigest()!=digest:
                    raise ArtifactError("upload incomplete or digest mismatch")
                f.flush();os.fchmod(f.fileno(),0o400);os.fsync(f.fileno())
            try:
                os.link(temp,path,follow_symlinks=False)
            except FileExistsError:
                pass
            # No replacement of existing content, including corrupt content.
            self.read(project,digest,size)
            _fsync_dir(path.parent)
            _fsync_dir(self.root)
            return digest
        finally:
            os.unlink(temp)
