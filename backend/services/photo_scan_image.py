"""Normalize upload pixels before sending a photo to the model."""

from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

# The HEIF plugin delegates container transforms (irot/imir) to libheif
# and clears the redundant EXIF orientation on open.
register_heif_opener(thumbnails=False, depth_images=False)

MAX_PHOTO_BYTES = 20 * 1024 * 1024
MAX_PHOTO_PIXELS = 60_000_000
PHOTO_MIME_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
}


class PhotoImageError(ValueError):
    """An upload cannot be prepared for scanning."""


class PhotoTooLargeError(PhotoImageError):
    """Upload exceeds the per-file byte limit."""


class UnsupportedPhotoFormatError(PhotoImageError):
    """The bytes do not identify an accepted image format."""


def _has_supported_header(data: bytes) -> bool:
    # Only distinguish a recognizable but broken upload from an unsupported format.
    # A positive signature never bypasses the decoder or validates the upload.
    if data.startswith((b"\xff\xd8", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")):
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    return data[4:8] == b"ftyp" and any(
        data[offset:offset + 4] in (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis",
                                   b"hevm", b"hevs", b"mif1", b"msf1")
        for offset in (8, *range(16, min(len(data), int.from_bytes(data[:4], "big"), 128), 4))
    )


CLOCKWISE_TRANSPOSE = {
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def prepare_scan_image(data: bytes, rotation: int = 0) -> tuple[bytes, str]:
    if len(data) > MAX_PHOTO_BYTES:
        raise PhotoTooLargeError("写真は1枚20 MiB以下にしてください。")
    if not data:
        raise PhotoImageError("空のファイルです。別の写真を選んでください。")

    try:
        with Image.open(BytesIO(data), formats=[*PHOTO_MIME_TYPES, "HEIF"]) as source:
            if source.width * source.height > MAX_PHOTO_PIXELS:
                raise PhotoImageError("写真の解像度が高すぎます。別の写真を選んでください。")
            # Pillow opens MPO on its primary image. Keep MPO out of the
            # passthrough formats so only that image is encoded as JPEG below.
            if source.format not in ("HEIF", "MPO") and getattr(source, "is_animated", False):
                raise PhotoImageError("動く画像は読み取れません。静止画を選んでください。")
            source.load()
            mime = PHOTO_MIME_TYPES.get(source.format)
            if mime and not rotation and source.getexif().get(274, 1) == 1:
                return data, mime

            photo = ImageOps.exif_transpose(source)
            if rotation:
                photo = photo.transpose(CLOCKWISE_TRANSPOSE[rotation])
            with BytesIO() as output:
                photo.convert("RGB").save(output, format="JPEG", quality=92, subsampling=0)
                return output.getvalue(), "image/jpeg"
    except PhotoImageError:
        raise
    except UnidentifiedImageError:
        if not _has_supported_header(data):
            raise UnsupportedPhotoFormatError(
                "対応形式はJPEG・HEIC/HEIF・PNG・WebP・GIFの静止画です。"
            ) from None
        raise PhotoImageError("写真が破損しています。別の写真を選んでください。") from None
    except (OSError, ValueError, SyntaxError, RuntimeError, Image.DecompressionBombError):
        raise PhotoImageError(
            "写真を開けませんでした。別の写真を選ぶか、撮り直してください。"
            "対応形式はJPEG・HEIC/HEIF・PNG・WebP・GIFの静止画です。"
        ) from None


def orientation_reference(data: bytes) -> bytes:
    """Build a bounded grid of the same photo at four right-angle orientations."""
    tile = 1024
    with Image.open(BytesIO(data)) as source:
        source.thumbnail((tile, tile))
        with source.convert("RGB") as preview, Image.new("RGB", (2 * tile, 2 * tile), "white") as grid:
            for index, rotation in enumerate((0, 90, 180, 270)):
                view = preview.transpose(CLOCKWISE_TRANSPOSE[rotation]) if rotation else preview
                x = index % 2 * tile + (tile - view.width) // 2
                y = index // 2 * tile + (tile - view.height) // 2
                grid.paste(view, (x, y))
                if rotation:
                    view.close()
            with BytesIO() as output:
                grid.save(output, "JPEG", quality=90)
                return output.getvalue()
