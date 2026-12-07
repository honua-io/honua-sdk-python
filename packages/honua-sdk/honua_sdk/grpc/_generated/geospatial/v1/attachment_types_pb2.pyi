from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Iterable as _Iterable, Mapping as _Mapping, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class AttachmentParent(_message.Message):
    __slots__ = ("service_id", "layer_id", "object_id", "global_id")
    SERVICE_ID_FIELD_NUMBER: _ClassVar[int]
    LAYER_ID_FIELD_NUMBER: _ClassVar[int]
    OBJECT_ID_FIELD_NUMBER: _ClassVar[int]
    GLOBAL_ID_FIELD_NUMBER: _ClassVar[int]
    service_id: str
    layer_id: int
    object_id: int
    global_id: str
    def __init__(self, service_id: _Optional[str] = ..., layer_id: _Optional[int] = ..., object_id: _Optional[int] = ..., global_id: _Optional[str] = ...) -> None: ...

class AttachmentDescriptor(_message.Message):
    __slots__ = ("attachment_id", "name", "content_type", "size_bytes", "keywords", "global_id", "sha256")
    ATTACHMENT_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    SIZE_BYTES_FIELD_NUMBER: _ClassVar[int]
    KEYWORDS_FIELD_NUMBER: _ClassVar[int]
    GLOBAL_ID_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    attachment_id: int
    name: str
    content_type: str
    size_bytes: int
    keywords: _containers.RepeatedScalarFieldContainer[str]
    global_id: str
    sha256: bytes
    def __init__(self, attachment_id: _Optional[int] = ..., name: _Optional[str] = ..., content_type: _Optional[str] = ..., size_bytes: _Optional[int] = ..., keywords: _Optional[_Iterable[str]] = ..., global_id: _Optional[str] = ..., sha256: _Optional[bytes] = ...) -> None: ...

class ListAttachmentsRequest(_message.Message):
    __slots__ = ("parent", "content_types", "keywords", "page_size", "page_token")
    PARENT_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPES_FIELD_NUMBER: _ClassVar[int]
    KEYWORDS_FIELD_NUMBER: _ClassVar[int]
    PAGE_SIZE_FIELD_NUMBER: _ClassVar[int]
    PAGE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    parent: AttachmentParent
    content_types: _containers.RepeatedScalarFieldContainer[str]
    keywords: _containers.RepeatedScalarFieldContainer[str]
    page_size: int
    page_token: str
    def __init__(self, parent: _Optional[_Union[AttachmentParent, _Mapping]] = ..., content_types: _Optional[_Iterable[str]] = ..., keywords: _Optional[_Iterable[str]] = ..., page_size: _Optional[int] = ..., page_token: _Optional[str] = ...) -> None: ...

class ListAttachmentsResponse(_message.Message):
    __slots__ = ("attachments", "next_page_token")
    ATTACHMENTS_FIELD_NUMBER: _ClassVar[int]
    NEXT_PAGE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    attachments: _containers.RepeatedCompositeFieldContainer[AttachmentDescriptor]
    next_page_token: str
    def __init__(self, attachments: _Optional[_Iterable[_Union[AttachmentDescriptor, _Mapping]]] = ..., next_page_token: _Optional[str] = ...) -> None: ...

class GetAttachmentUrlRequest(_message.Message):
    __slots__ = ("parent", "attachment_id")
    PARENT_FIELD_NUMBER: _ClassVar[int]
    ATTACHMENT_ID_FIELD_NUMBER: _ClassVar[int]
    parent: AttachmentParent
    attachment_id: int
    def __init__(self, parent: _Optional[_Union[AttachmentParent, _Mapping]] = ..., attachment_id: _Optional[int] = ...) -> None: ...

class GetAttachmentUrlResponse(_message.Message):
    __slots__ = ("url", "expires_at_utc_ms", "attachment")
    URL_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_UTC_MS_FIELD_NUMBER: _ClassVar[int]
    ATTACHMENT_FIELD_NUMBER: _ClassVar[int]
    url: str
    expires_at_utc_ms: int
    attachment: AttachmentDescriptor
    def __init__(self, url: _Optional[str] = ..., expires_at_utc_ms: _Optional[int] = ..., attachment: _Optional[_Union[AttachmentDescriptor, _Mapping]] = ...) -> None: ...

class AttachmentUpload(_message.Message):
    __slots__ = ("parent", "name", "content_type", "keywords", "size_bytes", "sha256", "replace_attachment_id", "idempotency_key")
    PARENT_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    KEYWORDS_FIELD_NUMBER: _ClassVar[int]
    SIZE_BYTES_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    REPLACE_ATTACHMENT_ID_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    parent: AttachmentParent
    name: str
    content_type: str
    keywords: _containers.RepeatedScalarFieldContainer[str]
    size_bytes: int
    sha256: bytes
    replace_attachment_id: int
    idempotency_key: str
    def __init__(self, parent: _Optional[_Union[AttachmentParent, _Mapping]] = ..., name: _Optional[str] = ..., content_type: _Optional[str] = ..., keywords: _Optional[_Iterable[str]] = ..., size_bytes: _Optional[int] = ..., sha256: _Optional[bytes] = ..., replace_attachment_id: _Optional[int] = ..., idempotency_key: _Optional[str] = ...) -> None: ...

class UploadAttachmentRequest(_message.Message):
    __slots__ = ("upload", "content")
    UPLOAD_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    upload: AttachmentUpload
    content: bytes
    def __init__(self, upload: _Optional[_Union[AttachmentUpload, _Mapping]] = ..., content: _Optional[bytes] = ...) -> None: ...

class UploadAttachmentResponse(_message.Message):
    __slots__ = ("attachment",)
    ATTACHMENT_FIELD_NUMBER: _ClassVar[int]
    attachment: AttachmentDescriptor
    def __init__(self, attachment: _Optional[_Union[AttachmentDescriptor, _Mapping]] = ...) -> None: ...

class BeginAttachmentUploadRequest(_message.Message):
    __slots__ = ("upload",)
    UPLOAD_FIELD_NUMBER: _ClassVar[int]
    upload: AttachmentUpload
    def __init__(self, upload: _Optional[_Union[AttachmentUpload, _Mapping]] = ...) -> None: ...

class AttachmentUploadSession(_message.Message):
    __slots__ = ("session_id", "expires_at_utc_ms", "next_offset_bytes", "max_chunk_bytes")
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_UTC_MS_FIELD_NUMBER: _ClassVar[int]
    NEXT_OFFSET_BYTES_FIELD_NUMBER: _ClassVar[int]
    MAX_CHUNK_BYTES_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    expires_at_utc_ms: int
    next_offset_bytes: int
    max_chunk_bytes: int
    def __init__(self, session_id: _Optional[str] = ..., expires_at_utc_ms: _Optional[int] = ..., next_offset_bytes: _Optional[int] = ..., max_chunk_bytes: _Optional[int] = ...) -> None: ...

class BeginAttachmentUploadResponse(_message.Message):
    __slots__ = ("session",)
    SESSION_FIELD_NUMBER: _ClassVar[int]
    session: AttachmentUploadSession
    def __init__(self, session: _Optional[_Union[AttachmentUploadSession, _Mapping]] = ...) -> None: ...

class UploadAttachmentChunkRequest(_message.Message):
    __slots__ = ("session_id", "offset_bytes", "content", "sha256")
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    OFFSET_BYTES_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    offset_bytes: int
    content: bytes
    sha256: bytes
    def __init__(self, session_id: _Optional[str] = ..., offset_bytes: _Optional[int] = ..., content: _Optional[bytes] = ..., sha256: _Optional[bytes] = ...) -> None: ...

class UploadAttachmentChunkResponse(_message.Message):
    __slots__ = ("session",)
    SESSION_FIELD_NUMBER: _ClassVar[int]
    session: AttachmentUploadSession
    def __init__(self, session: _Optional[_Union[AttachmentUploadSession, _Mapping]] = ...) -> None: ...

class CommitAttachmentUploadRequest(_message.Message):
    __slots__ = ("session_id",)
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    def __init__(self, session_id: _Optional[str] = ...) -> None: ...

class CommitAttachmentUploadResponse(_message.Message):
    __slots__ = ("attachment",)
    ATTACHMENT_FIELD_NUMBER: _ClassVar[int]
    attachment: AttachmentDescriptor
    def __init__(self, attachment: _Optional[_Union[AttachmentDescriptor, _Mapping]] = ...) -> None: ...

class AbortAttachmentUploadRequest(_message.Message):
    __slots__ = ("session_id",)
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    def __init__(self, session_id: _Optional[str] = ...) -> None: ...

class AbortAttachmentUploadResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class DeleteAttachmentRequest(_message.Message):
    __slots__ = ("parent", "attachment_id", "idempotency_key")
    PARENT_FIELD_NUMBER: _ClassVar[int]
    ATTACHMENT_ID_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    parent: AttachmentParent
    attachment_id: int
    idempotency_key: str
    def __init__(self, parent: _Optional[_Union[AttachmentParent, _Mapping]] = ..., attachment_id: _Optional[int] = ..., idempotency_key: _Optional[str] = ...) -> None: ...

class DeleteAttachmentResponse(_message.Message):
    __slots__ = ("attachment_id",)
    ATTACHMENT_ID_FIELD_NUMBER: _ClassVar[int]
    attachment_id: int
    def __init__(self, attachment_id: _Optional[int] = ...) -> None: ...
