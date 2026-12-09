import logging
import os
from logging.handlers import RotatingFileHandler


def setup_logging(log_file: str, name: str = "email2print") -> logging.Logger:
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logger.addHandler(console)
    max_mb = int(os.getenv("LOG_MAX_MB", "5") or 5)
    backups = int(os.getenv("LOG_BACKUPS", "5") or 5)
    fh = RotatingFileHandler(log_file, maxBytes=max_mb * 1024 * 1024, backupCount=backups, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    return logger
