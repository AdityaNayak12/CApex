"""Start the real FastAPI app for the end-to-end test.

Run as: python e2e_server.py <db_file> <port>   (cwd=backend, PYTHONPATH=backend)
Seeds an org, a partner user, one entity and one connector token, prints one JSON
line with the ids and the plaintext token, then serves until killed.
Lives in the same process boundary as the backend so its imports never mix with the client's.
"""

import json
import os
import sys
from decimal import Decimal

db_file, port = sys.argv[1], int(sys.argv[2])
os.environ["DATABASE_URL"] = "sqlite:///" + db_file
os.environ.setdefault("SECRET_KEY", "e2e-secret-key-for-connector-tests-0123456789")
os.environ.setdefault("GOOGLE_CLIENT_ID", "e2e-client-id.apps.googleusercontent.com")

import uvicorn  # noqa: E402
from app.auth.connector_auth import mint_token  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import ConnectorToken, Entity, Organization, User  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(bind=engine)
with SessionLocal() as db:
    org = Organization(name="E2E Firm")
    db.add(org)
    db.flush()
    user = User(organization_id=org.id, email="partner@e2e.example", role="partner", email_verified=True)
    entity = Entity(organization_id=org.id, name="Synthetic Traders", materiality_threshold=Decimal("1000"))
    db.add_all([user, entity])
    db.flush()
    plaintext, prefix, token_hash = mint_token()
    db.add(ConnectorToken(organization_id=org.id, created_by_user_id=user.id, name="E2E PC",
                          token_prefix=prefix, token_hash=token_hash))
    db.commit()
    print(json.dumps({"entity_id": entity.id, "token": plaintext, "org": "E2E Firm"}), flush=True)

uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
