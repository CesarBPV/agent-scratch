"""Carga el ledger sintético (dev/claims/ledger.json) en el contenedor del equipo en Cosmos. Idempotente: upsert.

    uv run python dev/claims/seed.py                 # clientes, operaciones y comisiones
    uv run python dev/claims/seed.py --reset-claims  # además borra reclamos, eventos y evaluaciones (para empezar la demo)

Nunca toca las sesiones del chat: solo documentos con los `type` de los reclamos. Usa COSMOS_* del .env y tu az login.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent.infrastructure.bootstrap import cosmos_container, load_ledger_file  # noqa: E402
from agent.infrastructure.config.settings import Settings  # noqa: E402
from agent.infrastructure.persistence.cosmos_claims import CosmosFeeLedger  # noqa: E402

CLAIM_TYPES = ("claim", "case_event", "eval_run", "eval_result")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset-claims", action="store_true", help="borra reclamos, eventos y evaluaciones")
    parser.add_argument("--ledger", type=Path, default=ROOT / "dev" / "claims" / "ledger.json")
    arguments = parser.parse_args()

    settings = Settings()
    if not settings.cosmos.endpoint:
        print("Falta COSMOS_ENDPOINT en el .env: sin Cosmos, el agente usa el ledger en memoria y no hace falta sembrar.")
        return 1
    container = cosmos_container(settings.cosmos)
    source = load_ledger_file(arguments.ledger)
    target = CosmosFeeLedger(container)

    if arguments.reset_claims:
        removed = 0
        for kind in CLAIM_TYPES:
            items = container.query_items("SELECT c.id, c.userId FROM c WHERE c.type = @type",
                                          parameters=[{"name": "@type", "value": kind}], enable_cross_partition_query=True)
            for item in items:
                container.delete_item(item=item["id"], partition_key=item["userId"])
                removed += 1
        print(f"Borrados {removed} documentos de reclamos, eventos y evaluaciones.")
        # las comisiones devueltas en la demo vuelven a su estado original con el upsert de abajo

    customers = source.customers()
    for customer in customers:
        target.save_customer(customer)
        for transaction in source.transactions(customer.id):
            target.save_transaction(transaction)
        for fee in source.fees(customer.id):
            target.save_fee(fee)
    fees = sum(len(source.fees(customer.id)) for customer in customers)
    print(f"Ledger en {settings.cosmos.database}/{settings.cosmos.container}: {len(customers)} clientes, {fees} comisiones.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
