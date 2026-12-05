import decimal
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict

decimal.getcontext().prec = 60
NL = chr(10)
MAX_BYTES = 1000000
MAX_ITEMS = 1000
MAX_BPS = 65535
BIG = Decimal(10) ** 18
SCALE = 10 ** 18
SECONDS_PER_YEAR = 31536000
DEFAULT_TOLERANCE = "0.000001"
DEFAULT_CONSTANTS: Dict[str, str] = {
    "close_factor": "0.5",
    "hf_threshold": "0.95",
    "min_base_max_close": "2000",
    "min_leftover": "1000",
}


class InputError(Exception):
    pass


@dataclass
class Finding:
    where: str
    check: str
    severity: str
    message: str
