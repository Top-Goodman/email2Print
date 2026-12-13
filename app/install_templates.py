"""Install the shipped confirmation templates into the templates volume.

* missing templates are copied
* templates that are byte-identical to an older shipped default (i.e. never
  edited by the user) are upgraded to the new multi-file versions
* edited templates are left alone; old single-file templates keep working
  because `filename`/`status` are still provided to them
* default.j2 (old copy of default_en.j2) is kept and upgraded the same way
* active_template.txt pointing to a template that no longer exists
  (e.g. the removed default.html) is set aside as active_template.txt.bak
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys

# sha256 of shipped template versions up to commit c851c0d
OLD_DEFAULTS = {
    "5ad73719b448b9b83d83444a045e800291c1259cb5ebf6ec7d58061e5b5a03fd",  # default.j2 / default_en.j2
    "2e8736943a2ac64f78cfbdc1dca4bc75826ce8f5ba4b45cf60d26d93b51ba356",  # default_de.j2
    "43693033d147ae00dee23eeeb1ca18f9b2ce89fc2a2ad8210f5328b040ed2e55",  # default_es.j2
    "f42f3b8d6b5d4ae7a924d6c49d7647ea7a139b13e7343f56d01f9155b523cef5",  # fancy.j2
}


def _hash(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def install(src_dir: str, dst_dir: str, data_dir: str, log=print) -> None:
    os.makedirs(dst_dir, exist_ok=True)
    for name in sorted(os.listdir(src_dir)):
        if not name.endswith((".j2", ".txt")):
            continue
        src, dst = os.path.join(src_dir, name), os.path.join(dst_dir, name)
        if not os.path.exists(dst):
            shutil.copyfile(src, dst)
            log(f"[templates] installed {name}")
        elif _hash(dst) in OLD_DEFAULTS:
            shutil.copyfile(src, dst)
            log(f"[templates] upgraded unmodified {name} to the summary version")
    # default.j2 was shipped as a copy of default_en.j2. It may be configured as
    # CONFIRM_TEMPLATE, so keep it and upgrade it to the new English version.
    legacy = os.path.join(dst_dir, "default.j2")
    if os.path.exists(legacy) and _hash(legacy) in OLD_DEFAULTS:
        shutil.copyfile(os.path.join(src_dir, "default_en.j2"), legacy)
        log("[templates] upgraded unmodified default.j2 (English summary version)")

    active = os.path.join(data_dir, "active_template.txt")
    if os.path.exists(active):
        with open(active, encoding="utf-8") as f:
            name = f.read().strip()
        if name and not os.path.exists(os.path.join(dst_dir, name)):
            os.replace(active, active + ".bak")
            log(f"[templates] active template {name!r} no longer exists, using CONFIRM_TEMPLATE "
                f"(old setting kept as active_template.txt.bak)")


if __name__ == "__main__":
    install(sys.argv[1], sys.argv[2], sys.argv[3])
