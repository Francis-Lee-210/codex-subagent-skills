"""Win32 private state and process ownership for the native Relay workers."""
import ctypes
from ctypes import wintypes as w
from functools import lru_cache
import msvcrt
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
security = ctypes.WinDLL("advapi32", use_last_error=True)
P = ctypes.c_void_p
PP = ctypes.POINTER(P)
DWORD_PTR = ctypes.POINTER(w.DWORD)
INVALID_HANDLE = P(-1).value


def native(dll, name, result, *arguments):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = arguments
    return fn


close_handle = native(kernel, "CloseHandle", w.BOOL, w.HANDLE)
local_free = native(kernel, "LocalFree", P, P)
open_process = native(kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
current_process = native(kernel, "GetCurrentProcess", w.HANDLE)
get_times = native(kernel, "GetProcessTimes", w.BOOL, w.HANDLE, P, P, P, P)
wait = native(kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
open_token = native(security, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, PP)
token_info = native(security, "GetTokenInformation", w.BOOL, w.HANDLE, w.DWORD, P, w.DWORD, DWORD_PTR)
sid_string = native(security, "ConvertSidToStringSidW", w.BOOL, P, PP)
sddl_to_sd = native(security, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                    w.BOOL, w.LPCWSTR, w.DWORD, PP, DWORD_PTR)
get_security = native(security, "GetSecurityInfo", w.DWORD, w.HANDLE, w.DWORD, w.DWORD, PP, PP, PP, PP, PP)
get_ace = native(security, "GetAce", w.BOOL, P, w.DWORD, PP)
mkdir = native(kernel, "CreateDirectoryW", w.BOOL, w.LPCWSTR, P)
create_file = native(kernel, "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, P, w.DWORD, w.DWORD, P)
get_file_info = native(kernel, "GetFileInformationByHandleEx", w.BOOL, w.HANDLE, w.DWORD, P, w.DWORD)


get_file_type = native(kernel, "GetFileType", w.DWORD, w.HANDLE)
set_pipe_state = native(kernel, "SetNamedPipeHandleState", w.BOOL, w.HANDLE, DWORD_PTR, P, P)


def prepare_output(fd):
    """Leave regular files alone. Keep worker output nonblocking on Python 3.11 too."""
    handle = msvcrt.get_osfhandle(fd)
    if get_file_type(handle) == 3:  # FILE_TYPE_PIPE
        if sys.version_info >= (3, 12):
            os.set_blocking(fd, False)
        else:
            mode = w.DWORD(1)  # PIPE_NOWAIT
            checked(set_pipe_state(handle, ctypes.byref(mode), None, None))


class SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", w.DWORD), ("descriptor", P), ("inherit", w.BOOL)]


class AclHeader(ctypes.Structure):
    _fields_ = [("revision", w.BYTE), ("reserved", w.BYTE), ("size", w.WORD), ("count", w.WORD)]


def checked(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def sid_text(sid):
    text = P()
    checked(sid_string(sid, ctypes.byref(text)))
    try:
        return ctypes.wstring_at(text)
    finally:
        local_free(text)


@lru_cache(maxsize=1)
def token_sids():
    token = P()
    checked(open_token(current_process(), 8, ctypes.byref(token)))  # TOKEN_QUERY
    try:
        result = []
        for kind in (1, 4):  # TokenUser and TokenOwner (can be Administrators when elevated)
            size = w.DWORD()
            token_info(token, kind, None, 0, ctypes.byref(size))
            buf = ctypes.create_string_buffer(size.value)
            checked(token_info(token, kind, buf, size, ctypes.byref(size)))
            result.append(sid_text(P.from_buffer(buf)))
        return tuple(result)
    finally:
        close_handle(token)


@lru_cache(maxsize=1)
def private_attributes():
    # This immutable descriptor lives with the process. Children inherit its DACL.
    user = token_sids()[0]
    sddl = f"O:{user}D:P(A;OICI;FA;;;{user})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
    descriptor = P()
    checked(sddl_to_sd(sddl, 1, ctypes.byref(descriptor), None))
    return SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)


def check_private_handle(handle, *, after_sandbox=False):
    """Validate the opened object itself, including its owner, reparse bit and DACL."""
    attributes = (w.DWORD * 2)()
    checked(get_file_info(handle, 9, attributes, ctypes.sizeof(attributes)))  # FileAttributeTagInfo
    if attributes[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("private state cannot be a reparse point")
    owner, acl, descriptor = P(), P(), P()
    error = get_security(handle, 1, 5, ctypes.byref(owner), None, ctypes.byref(acl), None,
                         ctypes.byref(descriptor))  # SE_FILE_OBJECT, OWNER | DACL
    if error:
        raise ctypes.WinError(error)
    try:
        user, default_owner = token_sids()
        if not owner or sid_text(owner) not in (user, default_owner) or not acl:
            raise ValueError("private state requires the current owner and a restricted DACL")
        if after_sandbox:
            # The sandbox may have granted its own account access to its temporary
            # runtime. Its parent identity and marker are matched before removal.
            return
        allowed = {user, "S-1-5-18", "S-1-5-32-544", "S-1-3-4"}  # SYSTEM, admins, owner rights
        for index in range(AclHeader.from_address(acl.value).count):
            ace = P()
            checked(get_ace(acl, index, ctypes.byref(ace)))
            ace_type = ctypes.c_ubyte.from_address(ace.value).value
            if ace_type == 1:  # ACCESS_DENIED_ACE
                continue
            # ACCESS_ALLOWED_ACE contains its SID after a 4-byte header and access mask.
            if ace_type != 0 or sid_text(ace.value + 8) not in allowed:
                raise ValueError("private state grants access to an unexpected principal")
    finally:
        local_free(descriptor)


def owned_path(path, *, after_sandbox=False):
    # READ_CONTROL | FILE_READ_ATTRIBUTES, share read/write/delete. Open the reparse point itself.
    handle = create_file(str(path), 0x20080, 7, None, 3, 0x02200000, None)
    if handle == INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        check_private_handle(handle, after_sandbox=after_sandbox)
    finally:
        close_handle(handle)
    return path.lstat()


def directory(path, create=False):
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not mkdir(str(path), ctypes.byref(private_attributes())) and ctypes.get_last_error() != 183:
            raise ctypes.WinError(ctypes.get_last_error())
    if not stat.S_ISDIR(owned_path(path).st_mode):
        raise ValueError("private state directory expected")


def remove_runtime(path, snapshot):
    # Bun can leave mapped DLLs and read-only binaries in its own temporary tree.
    def remove(entry, operation):
        deadline = time.monotonic() + 3
        while True:
            try:
                operation(entry)
                return
            except PermissionError as error:
                if error.winerror not in (5, 32) or time.monotonic() >= deadline:
                    raise
                attributes = entry.lstat().st_file_attributes
                if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError("runtime contains an unsafe entry") from error
                if attributes & stat.FILE_ATTRIBUTE_READONLY:
                    os.chmod(entry, stat.S_IWRITE)
                time.sleep(0.05)

    # Keep the recorded marker until all other entries have been removed. A mapped
    # DLL may outlive this attempt; a later owner must be able to verify and retry.
    for current, dirs, files in os.walk(path, topdown=False):
        parent = Path(current)
        for name in files:
            entry = parent / name
            if entry != snapshot:
                remove(entry, os.unlink)
        for name in dirs:
            remove(parent / name, os.rmdir)
    remove(snapshot, os.unlink)
    remove(path, os.rmdir)


def open_private_fd(path, flags, mode=0o600):
    access = 0x20080  # READ_CONTROL | FILE_READ_ATTRIBUTES, including on write-only handles
    if not flags & os.O_WRONLY:
        access |= 0x80000000
    if flags & (os.O_WRONLY | os.O_RDWR):
        access |= 0x40000000
    disposition = 1 if flags & os.O_EXCL else (4 if flags & os.O_CREAT else 3)
    attributes = ctypes.byref(private_attributes()) if flags & os.O_CREAT else None
    handle = create_file(str(path), access, 7, attributes, disposition, 0x00200000, None)
    if handle == INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        check_private_handle(handle)
        fd = msvcrt.open_osfhandle(handle, (flags & (os.O_WRONLY | os.O_RDWR)) | os.O_BINARY)
    except BaseException:
        close_handle(handle)
        raise
    return fd


def lock_fd(fd, unlock=False):
    # Lock beyond the data rather than locking a JSON byte: Windows locks are mandatory.
    offset = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, 1 << 40, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
        except PermissionError as error:
            if not unlock:
                raise BlockingIOError("private state lock is held") from error
            raise
    finally:
        os.lseek(fd, offset, os.SEEK_SET)


create_job = native(kernel, "CreateJobObjectW", w.HANDLE, P, w.LPCWSTR)
open_job = native(kernel, "OpenJobObjectW", w.HANDLE, w.DWORD, w.BOOL, w.LPCWSTR)
set_job = native(kernel, "SetInformationJobObject", w.BOOL, w.HANDLE, w.DWORD, P, w.DWORD)
query_job = native(kernel, "QueryInformationJobObject", w.BOOL, w.HANDLE, w.DWORD, P, w.DWORD, DWORD_PTR)
assign_job = native(kernel, "AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
terminate_job = native(kernel, "TerminateJobObject", w.BOOL, w.HANDLE, w.UINT)
create_snapshot = native(kernel, "CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD)
thread_first = native(kernel, "Thread32First", w.BOOL, w.HANDLE, P)
thread_next = native(kernel, "Thread32Next", w.BOOL, w.HANDLE, P)
open_thread = native(kernel, "OpenThread", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
resume_thread = native(kernel, "ResumeThread", w.DWORD, w.HANDLE)


class BasicLimits(ctypes.Structure):
    _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong), ("flags", w.DWORD),
                ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t), ("processes", w.DWORD),
                ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [("basic", BasicLimits), ("io", ctypes.c_ulonglong * 6), ("memory", ctypes.c_size_t * 4)]


class Accounting(ctypes.Structure):
    _fields_ = [("times", ctypes.c_longlong * 4), ("page_faults", w.DWORD), ("total", w.DWORD),
                ("active", w.DWORD), ("terminated", w.DWORD)]


class ThreadEntry(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("tid", w.DWORD), ("pid", w.DWORD),
                ("base_priority", w.LONG), ("priority_change", w.LONG), ("flags", w.DWORD)]


def birth(handle):
    times = (ctypes.c_ulonglong * 4)()
    checked(get_times(handle, *(ctypes.byref(times, n * 8) for n in range(4))))
    return f"win:{times[0]}"


def process_status(pid):
    """Distinguish a vanished PID from a live or inaccessible process."""
    handle = open_process(0x101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        if ctypes.get_last_error() == 87:  # ERROR_INVALID_PARAMETER for a nonexistent PID
            return None, False
        return None, True
    try:
        return birth(handle), wait(handle, 0) != 0
    finally:
        close_handle(handle)


def job_name(pid, identity):
    return f"Local\\CodexRelayJob-{pid}-{identity.split(':')[1]}"


def active_processes(handle):
    info = Accounting()
    checked(query_job(handle, 1, ctypes.byref(info), ctypes.sizeof(info), None))
    return info.active


def tree_gone(pid, identity):
    current, alive = process_status(pid)
    if alive and (current is None or current == identity):
        return False
    handle = open_job(0x0004, False, job_name(pid, identity))  # JOB_OBJECT_QUERY
    if not handle:
        return ctypes.get_last_error() == 2  # Named job vanished after all its handles/processes exited.
    try:
        return active_processes(handle) == 0
    finally:
        close_handle(handle)


class ProcessJob:
    """An OS-owned tree. A worker exit closes the only long-lived job handle."""
    def __init__(self, proc):
        self.proc = proc
        self.identity = birth(int(proc._handle))
        self.handle = checked(create_job(ctypes.byref(private_attributes()), job_name(proc.pid, self.identity)))
        if ctypes.get_last_error() == 183:
            self.close()
            raise ValueError("unexpected existing worker job")
        try:
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            checked(set_job(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
            checked(assign_job(self.handle, int(proc._handle)))
        except BaseException:
            self.close()
            raise

    def stop(self):
        if self.handle and active_processes(self.handle):
            checked(terminate_job(self.handle, 1))
        self.proc.wait(timeout=5)
        deadline = time.monotonic() + 5
        while self.handle and active_processes(self.handle):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.03)
        return True

    def close(self):
        if self.handle:
            close_handle(self.handle)
            self.handle = None


def popen_job(argv, **kwargs):
    # Popen owns the standard I/O handles. Start suspended so even the first CLI
    # subprocess is born inside our job. Nested Codex sandbox jobs remain children.
    proc = subprocess.Popen(argv, creationflags=0x00000004, **kwargs)  # CREATE_SUSPENDED
    job = None
    try:
        job = ProcessJob(proc)
        snapshot = create_snapshot(0x00000004, 0)  # TH32CS_SNAPTHREAD
        if snapshot == INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = ThreadEntry()
            entry.size = ctypes.sizeof(entry)
            more = thread_first(snapshot, ctypes.byref(entry))
            while more and entry.pid != proc.pid:
                more = thread_next(snapshot, ctypes.byref(entry))
            if not more:
                raise RuntimeError("could not find the suspended launcher thread")
            thread = checked(open_thread(0x0002, False, entry.tid))  # THREAD_SUSPEND_RESUME
            try:
                if resume_thread(thread) == 0xffffffff:
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                close_handle(thread)
        finally:
            close_handle(snapshot)
        proc.relay_job = job
        return proc
    except BaseException:
        proc.kill()
        if job:
            job.close()
        proc.wait()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream:
                stream.close()
        raise
