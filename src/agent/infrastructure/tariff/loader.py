import json
from pathlib import Path

from agent.domain.tariff import TariffCatalog, TariffEntry

TARIFF_DIR = Path(__file__).parent


def has_tariff(domain: str) -> bool:
    """Solo los dominios con tarifario ejecutable atienden reclamos (hoy, fees)."""
    return (TARIFF_DIR / f"{domain}.json").is_file()


def load_tariff(domain: str) -> TariffCatalog:
    """El tarifario ejecutable del dominio. Viaja dentro del paquete: la imagen desplegada no lleva data/."""
    path = TARIFF_DIR / f"{domain}.json"
    if not path.is_file():
        raise ValueError(f"No hay tarifario ejecutable para el dominio '{domain}' ({path.name}).")
    return TariffCatalog([TariffEntry.model_validate(row) for row in json.loads(path.read_text(encoding="utf-8"))])
