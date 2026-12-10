"""python -m ratesjos 200 MXN  — funciona aunque la carpeta Scripts no esté en el PATH."""
import sys

from .cli import main

sys.exit(main())
