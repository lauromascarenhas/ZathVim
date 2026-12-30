"""Permite executar via `python3 -m zathvim [arquivo.pdf]`."""

from .app import main

if __name__ == "__main__":
    raise SystemExit(main())
