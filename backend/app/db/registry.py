"""Every module that defines tables. Importing this registers the full schema on Base.metadata,
so string relationships resolve and Alembic sees every table."""

from app.db import models  # noqa: F401
from app.audit import controls, evidence, packs, planning, reconciliations, workpapers  # noqa: F401
from app.financials import models as financials_models  # noqa: F401
from app.jobs import models as jobs_models  # noqa: F401
from app.tds import models as tds_models  # noqa: F401
from app.payroll import models as payroll_models  # noqa: F401
from app.ais import models as ais_models  # noqa: F401
