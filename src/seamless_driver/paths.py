"""Rutas de la app, iguales en el repositorio y en la copia instalada."""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parents[1]  # contiene src/, assets/, requirements/, venv/ y models/
