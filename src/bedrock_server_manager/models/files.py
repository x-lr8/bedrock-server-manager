"""File manager API models."""

from pydantic import Field

from .common import APIRequest, APIResponse


class FileEntry(APIResponse):
    name: str
    directory: bool
    size: int
    modified: float
    protected: bool


class FileListing(APIResponse):
    entries: list[FileEntry]
    running: bool


class FileText(APIResponse):
    content: str
    revision: str


class FileSave(APIRequest):
    path: str = Field(min_length=1, max_length=2048)
    content: str = Field(max_length=1048576)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class FileCreate(APIRequest):
    path: str = Field(min_length=1, max_length=2048)
    directory: bool = False


class FileMove(APIRequest):
    path: str = Field(min_length=1, max_length=2048)
    destination: str = Field(min_length=1, max_length=2048)


class FileResult(APIResponse):
    status: str = "success"
