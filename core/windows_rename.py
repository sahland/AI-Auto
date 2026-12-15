"""Layout of the Windows x64 FILE_RENAME_INFORMATION publication buffer."""

import ctypes as C


class RenameInformation(C.Structure):
    _fields_ = [("replace", C.c_ubyte), ("root", C.c_void_p), ("length", C.c_uint32),
                ("name", C.c_uint16 * 1)]


def rename_buffer(parent, destination, *, exclusive):
    encoded = destination.encode("utf-16-le")
    buffer = C.create_string_buffer(C.sizeof(RenameInformation) + len(encoded))
    rename = RenameInformation.from_buffer(buffer)
    rename.replace = not exclusive
    rename.root = parent
    rename.length = len(encoded)
    C.memmove(C.addressof(buffer) + RenameInformation.name.offset, encoded, len(encoded))
    return buffer
