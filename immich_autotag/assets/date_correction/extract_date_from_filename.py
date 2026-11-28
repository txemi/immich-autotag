"""
Date patterns in filenames and their origin:

- WhatsApp: IMG-YYYYMMDD-WAxxxx.jpg, WhatsApp Image YYYY-MM-DD at HH.MM.SS.jpg
  Origin: Photos and videos sent/received via WhatsApp.
  Enum: WHATSAPP_FILENAME, WHATSAPP_PATH

- Android/Samsung camera: YYYYMMDD_HHMMSS.jpg
  Origin: Photos taken with the Android/Samsung camera app (default on many mobiles).
  Enum: FILENAME

- iPhone: YYYY-MM-DD_HHMMSS.jpg
  Origin: Photos taken with the iPhone camera app.
  Enum: FILENAME

- Camera uploads: YYYY-MM-DD HH.MM.SS.jpg
  Origin: photos uploaded by cloud storage camera-upload features, which rename
  them with the capture date and a space before the time.
  Enum: FILENAME

- Epoch in milliseconds: 1377156428704.jpg
  Origin: some messaging and social apps name saved images with the Unix time in
  milliseconds. The instant is absolute (UTC), so it is returned timezone-aware.
  Only a name that is just the number is read, and only values between 2000 and
  2030, so other 13-digit numbers are not taken for dates.
  Enum: FILENAME

- Other apps/cameras: May vary, but usually follow similar patterns.

"""

import os
import re
from datetime import UTC, datetime
from typing import Optional

from typeguard import typechecked


@typechecked
def extract_date_from_filename(filename: str) -> Optional[datetime]:
    """
    Extracts dates from common mobile/camera filenames.
    Supported patterns:
    - Android/Samsung: YYYYMMDD_HHMMSS.jpg
    - iPhone: YYYY-MM-DD_HH-MM-SS.jpg
    - Camera uploads: YYYY-MM-DD HH.MM.SS.jpg
    - Epoch in milliseconds: 1377156428704.jpg (returned timezone-aware, UTC)
    - Others: can be added here
    """
    # Android/Samsung: 20251215_092429.jpg
    m = re.search(r"(\d{8})[_-](\d{6})", filename)
    if m:
        date_str = m.group(1)
        time_str = m.group(2)
        try:
            return datetime.strptime(date_str + time_str, "%Y%m%d%H%M%S")
        except Exception:
            return None
    # iPhone: 2025-12-15_09-24-29.jpg; camera uploads: 2012-08-08 05.51.03.jpg
    m = re.search(
        r"(\d{4})-(\d{2})-(\d{2})[_ -](\d{2})[-_.](\d{2})[-_.](\d{2})", filename
    )
    if m:
        try:
            return datetime(
                int(m.group(1)),
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
                int(m.group(6)),
            )
        except Exception:
            return None
    # Epoch in milliseconds: 1377156428704.jpg. Only when the whole name is the
    # number, so ids with 13 digits inside a longer name are not taken for dates.
    m = _EPOCH_NAME.fullmatch(os.path.basename(filename))
    if m:
        dt = datetime.fromtimestamp(int(m.group(1)) / 1000, tz=UTC)
        if _EPOCH_MIN <= dt < _EPOCH_MAX:
            return dt
    return None


@typechecked
def is_epoch_filename(filename: str) -> bool:
    """True if the whole file name is an epoch in milliseconds (1377156428704.jpg).

    Such a name is the instant an app saved the file, not the instant it was taken:
    a batch saved together gets names a few milliseconds apart.
    """
    return _EPOCH_NAME.fullmatch(os.path.basename(filename)) is not None


_EPOCH_NAME = re.compile(r"(\d{13})(?:\.\w+)?")


_EPOCH_MIN = datetime(2000, 1, 1, tzinfo=UTC)
_EPOCH_MAX = datetime(2031, 1, 1, tzinfo=UTC)
