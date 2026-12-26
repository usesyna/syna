"""The reader of uploaded files, offered to the connectors (``ctx.files``)."""

from syna_connector_sdk import FileText

from syna.config import get_settings
from syna.files.extract import detect
from syna.files.isolation import extract_isolated


class DocumentReader:
    """Reads a document a connector downloaded, within the limits of uploaded files."""

    @property
    def max_bytes(self) -> int:
        return get_settings().extract_max_mb * 2**20

    async def read(self, data: bytes, file_name: str) -> FileText:
        settings = get_settings()
        file_type, _ = detect(data, file_name)
        read = await extract_isolated(
            data,
            file_name=file_name,
            file_type=file_type,
            max_bytes=self.max_bytes,
            max_pages=settings.extract_max_pages,
            max_chars=settings.extract_max_chars,
            timeout_seconds=settings.extract_timeout_seconds,
            memory_bytes=settings.extract_memory_mb * 2**20,
        )
        detail = read.detail
        if read.scans:
            # Reading them takes minutes: a sync would hold up the other jobs of the server.
            detail = (
                f"{len(read.scans)} of its pages are scans, which a connection does not read: "
                "upload the file to Syna to have them read"
                if read.text
                else "It is a scan or a photo, which a connection does not read: upload the file "
                "to Syna to have it read"
            )
        return FileText(
            state=read.state.value,
            text=read.text,
            body_format=read.body_format,
            detail=detail,
            truncated=read.truncated,
        )
