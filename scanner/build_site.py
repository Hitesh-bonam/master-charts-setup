"""Render templates/ into docs/ (the static website GitHub Pages serves).

    python -m scanner.build_site
"""
from __future__ import annotations

import logging
import shutil
import time

from jinja2 import Environment, FileSystemLoader

from .config import DOCS, TEMPLATES, load_config

log = logging.getLogger("scanner.build_site")


def build_site(cfg: dict | None = None) -> None:
    cfg = cfg or load_config()
    DOCS.mkdir(parents=True, exist_ok=True)
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)
    version = str(int(time.time()))
    html = env.get_template("index.html").render(site=cfg["site"], version=version)
    (DOCS / "index.html").write_text(html, encoding="utf-8")
    src = TEMPLATES / "assets"
    dst = DOCS / "assets"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    (DOCS / ".nojekyll").write_text("", encoding="utf-8")       # serve files as-is
    log.info("site built into %s", DOCS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    build_site()
