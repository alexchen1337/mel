## Note

This file is symlinked as `AGENTS.md` for Claude Code agent use. Changes to either file affect both.

## Project Overview

This is **Melius Core**, a FastAPI-based backend service built with Python 3.12.9. The application uses SQLAlchemy for database access, Alembic for migrations, integrates with Supabase for authentication, and uses Temporal for workflow orchestration. The codebase follows a domain-driven design with strict separation of concerns.

## Development Setup

### Initial Setup
```bash
# Install Python 3.12.9
brew install pyenv
pyenv install 3.12.9
pyenv local 3.12.9

# Install dependencies and setup pre-commit
uv sync
pre-commit install
```

### Running the Application
We use OrbStack for Docker locally; it supports host networking without issues, which our compose setup relies on.
```bash
# Full Docker stack (Postgres, Supabase Auth, Temporal, FastAPI app)
# Note: Workers are NOT started by default (prod/QA use Temporal Cloud)
make up                # Start core services
make up-all            # Start all services
make down              # Stop and remove containers with volumes (fresh start)
make stop              # Stop services but keep volumes

# View logs
make logs        # All services
make logs-app    # App logs only

# Shell access
make shell       # Bash shell in app container
```

### Database Migrations
```bash
# Check for schema changes and generate migration
make gen-migration    # Prompts for migration message

# Apply migrations
make migrate         # Run pending migrations

# Full workflow: down -> up -> migrate -> gen-migration -> migrate
make dum
```

> Agents must never generate migration files themselves—always ask the user to handle migration generation.

### Testing
```bash
# Full test suite with fresh database
make test            # Runs: down, up, migrate, creates test DB, runs pytest

# Run specific tests (inside container or with uv run)
uv run pytest tests/                                    # All tests
uv run pytest tests/test_business/                      # Specific domain
uv run pytest tests/test_business/test_routes/test_signup.py  # Specific file
uv run pytest path::TestClass::test_case               # Specific test
```

### Linting and Type Checking
```bash
# Ruff (linting and formatting)
uv run ruff check --fix .    # Fix linting issues
uv run ruff format .         # Format code

# Mypy (type checking)
pre-commit run mypy --all-files    # Type check through pre-commit (recommended)

# Semgrep (custom security/pattern rules)
make semgrep-test           # Test semgrep rules locally
make semgrep-docker-test    # Test in Docker (used by CI)

# Run all pre-commit hooks
pre-commit run --all-files  # Run all hooks (ruff, mypy, semgrep, pyupgrade)
```

**IMPORTANT**: Always run `pre-commit run --all-files` after making any code changes to ensure all quality checks pass before committing.

### Pre-commit Hooks
The project enforces code quality through pre-commit hooks:
- **ruff**: Linting (E, F, I rules) and formatting (100 char line limit)
- **mypy**: Type checking
- **semgrep**: Custom rules (see `semgrep_rules/`)
- **pyupgrade**: Python syntax modernization

## Architecture

### Directory Structure

```
nagi/                          # Main application package
├── apps/                      # Domain-specific applications
│   ├── business/             # Business domain
│   │   ├── daos/            # Data access objects
│   │   ├── exceptions/      # Domain exceptions
│   │   ├── models.py        # SQLAlchemy models
│   │   ├── routes/          # FastAPI routers
│   │   ├── schemas/         # Pydantic request/response models
│   │   ├── services/        # Business logic
│   │   └── utils.py         # Domain utilities
│   ├── profile/             # Profile domain
│   └── authentication/      # Authentication domain
├── extensions/               # Core framework extensions
│   ├── core.py              # BaseModel, CurrentUser, JWT parsing
│   ├── database.py          # Database session management
│   ├── db_fields.py         # Custom SQLAlchemy field types
│   └── exceptions.py        # Global exception types
├── middleware/               # FastAPI middleware
│   ├── core.py              # Middleware registration
│   └── db_session.py        # DBSessionMiddleware (auto-commit/rollback)
├── security/                 # Security utilities
│   └── util.py              # JWT verification
├── workers/                  # Temporal workers
│   └── main.py              # Worker entrypoint
├── main.py                   # FastAPI app initialization
└── util.py                   # Global utilities

tests/                        # Test suite
├── conftest.py              # Pytest fixtures (db_session, clean_database, authed_client)
├── factories/               # Factory Boy factories for test data
├── test_business/           # Business domain tests
│   ├── test_daos/
│   ├── test_routes/
│   └── test_services/
└── test_profile/            # Profile domain tests

migrations/                   # Alembic database migrations
semgrep_rules/               # Custom semgrep security rules
```

### Core Architecture Principles

#### Database Session Management
- **No manual commits**: All requests run inside `DBSessionMiddleware` which auto-commits on success and rolls back on errors
- **Context-based sessions**: Use `from nagi.extensions.database import db` to access the current session via `db.session`
- **Managed transactions**: The `ManagedSession` class prevents direct `session.commit()` calls; middleware handles this
- Use `db.session.flush()` when you need IDs mid-request (e.g., for related inserts)
- Test fixtures use `db_session_context()` to set up proper session contexts

#### Domain-Driven Design
Each domain (business, profile, etc.) follows this structure:
- **models.py**: SQLAlchemy ORM models inheriting from `BaseModel`
- **daos/**: Data access layer - isolates all SQLAlchemy queries, returns domain objects
  - **SQLAlchemy 2.x syntax**: ALWAYS use `select()` syntax, NEVER use `.query()` (SQLAlchemy 1.x)
    - Good: `query = select(Model).where(Model.field == value)` then `db.session.execute(query).scalar_one_or_none()`
    - Bad: `db.session.query(Model).filter(Model.field == value).first()`
  - **Eager loading pattern**: Use `load_options` parameter (type: `Sequence[Any]`) to allow callers to specify eager loading strategies
  - **Prefer `selectinload`** over `joinedload` for relationship loading to avoid duplicate row issues and improve predictability
  - This is the standard pattern for DAOs that need flexible eager loading
- **services/**: Business logic layer - orchestrates DAOs and utilities, pure functions
- **routes/**: FastAPI routers - thin controllers that wire up dependencies and call services
- **schemas/**: Pydantic models for request/response validation
- **exceptions/**: Domain-specific exception types
- **utils.py**: Domain utilities and helpers

**Never import across domains** unless through a shared abstraction in `extensions/`.

#### Code Organization
- **`__init__.py` files**: Always keep these empty unless explicitly specified otherwise. Do not add imports or `__all__` declarations.
- **Import directly from the module files** (e.g., `from nagi.apps.shopify.workflows.upsert_shopify_products import start_workflow`)

**IMPORTANT**: Keep imports at module-level. Do NOT use function-level imports unless there's a specific reason (e.g., circular import resolution). Imports should be at the top of the file, not inside functions.

- **Import comments**: Do not add explanatory comments to import statements. The code should be self-documenting.
- **Docstrings**: Keep docstrings concise (single line preferred). Avoid Args/Returns sections as they go out of date easily - rely on type hints instead.
- **Exhaustive matching**: Prefer `match` with `assert_never` for exhaustive handling of enums/unions when practical.
- **Enum usage**: Avoid using `.value` on enums unless strictly necessary for external boundaries (e.g., serialization, DB persistence, third-party APIs). Prefer passing enum members directly within application code.
- **Function call parameters**: Always use explicit parameter names in function calls instead of positional arguments. This improves code clarity and prevents errors when function signatures change.
  ```python
  # Good: Explicit parameters
  result = extract_data(ad_data=ad_data, brand_id=brand_id)

  # Bad: Positional arguments
  result = extract_data(ad_data, brand_id)
  ```
- **Unused required parameters**: If a function signature requires a parameter that is intentionally unused (for example, framework callback interfaces), prefix the parameter name with `_` (e.g., `_hint`) instead of using no-op assignments.
- **Naming**: Avoid acronyms and abbreviations in variable names. Use full, descriptive names (e.g., `user_id` not `uid`, `workspace_id` not `ws_id`).

#### Authentication
- **Supabase Auth** integration via GoTrue (JWT-based)
- JWT validation in `get_current_auth_user_data()` dependency (nagi/extensions/core.py)
- Protected routes use: `APIRouter(dependencies=[Depends(get_current_auth_user_data)])`
- CurrentUser object provides: `user_id`, `email`, `claims`

#### Temporal Workflow Engine
- **Workers**: Deployed as separate containers (`docker-compose.yml` - 3 replicas)
- Worker entrypoint: `nagi/workers/main.py`
- Temporal server: `localhost:7233` (dev), UI at `localhost:8080`
- **Task Queues**: Use `TemporalTaskQueue` enum from `nagi.workers.enums` (e.g., `TemporalTaskQueue.STANDARD`, `TemporalTaskQueue.INTELLIGENCE`)
- Register workflows/activities using `temporal_registry.register_workflow()` and `temporal_registry.register_activity()`
- Configure workflows/activities in the worker's `Worker()` initialization

**Activities with Long-Running I/O**: Never use `@managed_transaction` on activities that do long-running operations (downloads, external API polling). The DB connection will sit idle and SSL timeouts will occur. Instead, use `managed_session()` for quick DB ops, then release.

### Database Schema
- Primary database: PostgreSQL 17
- Schemas: `workspace`, `profile` (plus Supabase's auth schema)
- Migrations: Alembic (autogenerate from SQLAlchemy models)
- All models inherit from `BaseModel` (nagi/extensions/core.py)
- Custom field types in `nagi/extensions/db_fields.py`

### Testing Strategy

#### Fixtures (tests/conftest.py)
- `db_session`: Auto-used fixture that wraps tests in a session context
- `clean_database`: Auto-used fixture that truncates tables after each test
- `authed_client`: TestClient for making authenticated requests
- `unauthed_client`: TestClient for making unauthenticated requests
- `workspace`: Creates a test workspace with default values
- `user`: Creates a test admin user in the workspace
- `editor_user`: Creates a test editor user in the workspace
- `setup_test_database`: Session-scoped fixture that creates schemas

#### Test Organization
- Mirror the app structure: `tests/test_<domain>/test_<layer>/`
- **Test naming convention**: `test_<function_name>__<test_case>` - function name, followed by two underscores, then the specific test case (e.g., `test_download__file_size_too_large`, `test_create_user__email_already_exists`)
- **Prefer using fixtures over direct factory calls** - Use fixtures like `workspace`, `user`, etc. whenever they meet your test needs
- Only call factories directly when you need custom values or multiple instances with specific configurations
- Mock external dependencies with `pytest-mock` (`mocker` fixture)
- Use `TestClient` for route testing
- Unit test services in isolation
- **Do NOT add custom pytest markers** (e.g., `@pytest.mark.custom_marker`) - they add complexity without clear benefit and are not configured to actually affect test behavior
- **Do NOT use `@pytest.mark.asyncio`** - async tests are automatically configured via the `anyio_backend` fixture in `tests/conftest.py`; the decorator is unnecessary and should be omitted
- **Do NOT write pointless comments about basic function calls. Keep docstrings concise and focused on the test case. Avoid redundant comments and only write comments when the code is non-obvious**

#### Factory Boy Best Practices
- **Always use `SubFactory`** for foreign key relationships instead of `LazyAttribute` or manually passing IDs
- Define relationships on models whenever possible to enable `SubFactory` usage
- Example:
  ```python
  # Good: Using SubFactory
  class ShopifyConnectionFactory(BaseModelFactory):
      workspace = factory.SubFactory(WorkspaceFactory)

  # Bad: Using LazyAttribute
  class ShopifyConnectionFactory(BaseModelFactory):
      workspace_id = factory.LazyAttribute(lambda obj: WorkspaceFactory().id)
  ```
- This approach:
  - Is more explicit and readable
  - Automatically handles the ID mapping
  - Allows tests to override relationships easily (e.g., `ShopifyConnectionFactory(workspace=my_workspace)`)
  - Reduces boilerplate and potential bugs

#### Running Tests
Tests require a separate test database (`postgres_test`). The `make test` command:
1. Tears down and rebuilds Docker environment
2. Creates test database
3. Runs migrations on test DB
4. Executes pytest with `TEST_DATABASE_URL` env var

## Important Code Patterns

### API Schema Compatibility
- **Do not make breaking API schema changes** that could break frontend clients.
- If a requested or necessary change introduces API schema breakage, **explicitly warn the user** and call out the breaking impact before proceeding.

### Custom Semgrep Rules
The codebase enforces custom patterns via semgrep:
- **no-datetime-without-timezone**: All datetime usage must be timezone-aware
- **no-enum-in-mapped-column**: Enums should use Text type with validation
- **no-base-model-without-args-or-name**: SQLAlchemy models must set `__tablename__` or `__table_args__`

### Environment Checking
**ALWAYS use `is_app_env()` for environment checks** instead of direct comparisons with `ENV_SETTINGS.ENV`.

## Service/DAO Guidance
- Avoid service functions that only wrap a DAO call; services should contain orchestration or business logic.
- Routes can call DAOs directly when no additional logic is required.
- Keep routes thin: define only FastAPI route handlers in `routes/`; move helper/utility functions into the corresponding `services/` module.
- Keep service code at a staff-level readability bar:
  - avoid over-bloated internal helper chains and unnecessary indirection
  - segment logic into clear, cohesive service functions with explicit responsibilities
  - prefer shallow control flow (guard clauses, linear happy paths) over deep nested conditionals
  - optimize for maintainability and scanability first; cleverness is a negative unless required

Run `make semgrep-test` to validate rules before committing.

### Environment Variables
Required env vars (see `.env.example`):
- `DATABASE_URL`: PostgreSQL connection string
- `TEST_DATABASE_URL`: Test database connection string
- `SUPABASE_URL`: Supabase Auth service URL
- `SUPABASE_JWT_SECRET`: JWT signing secret (must match Supabase)
- `APP_SIGNING_SECRET`: App-specific signing key for stateless operations
- `TEMPORAL_HOST`: Temporal server address

### Service Dependencies
The Docker Compose stack includes:
- **postgres**: PostgreSQL 17 (port 5432)
- **supabase-auth**: GoTrue auth service (port 9000)
- **temporal**: Temporal workflow server (port 7233)
- **temporal-ui**: Temporal web UI (port 8080)
- **redis**: Redis 7 cache server (port 6379)
- **app**: FastAPI application (port 8000)
- **worker**: Temporal workers (3 replicas) - NOT started by default; use `make up-with-workers` or `docker-compose up -d worker` when testing workflows locally

## Development Workflow

1. **Start services**: `make up` (or `make dum` for full reset with migrations)
2. **Make code changes**: Edit files in `nagi/`
3. **Create models**: Add/modify SQLAlchemy models in `nagi/apps/<domain>/models.py`
4. **Generate migration**: `make gen-migration` (if models changed)
5. **Apply migration**: `make migrate`
6. **Run tests**: `make test`
7. **Check linting**: `uv run ruff check --fix .`
8. **Type check**: `pre-commit run mypy --all-files`
9. **Commit**: Pre-commit hooks will run automatically

### Committing and Submitting PRs

Activate the virtual environment first so pre-commit hooks can find tools like mypy:

```bash
source .venv/bin/activate
```

Use Graphite (`gt`) for submitting PRs. Keep it simple:

```bash
git add .
git commit -m "Your commit message"
gt submit
```

Do NOT use flags like `--no-verify`, `--amend`, or other complex git commands. Let pre-commit hooks run naturally.

## Common Patterns

### Creating a New Route

```python
# nagi/apps/workspace/test_routes/example.py
from fastapi import APIRouter, Depends
from nagi.extensions.auth import CurrentAuthUserData, get_current_auth_user_data
from nagi.apps.workspace.schemas.example import ExampleRequest, ExampleResponse
from nagi.apps.workspace.services.example import create_example

router = APIRouter()


@router.post("/example", response_model=ExampleResponse)
def example_route(
        request: ExampleRequest,
        current_user: CurrentAuthUserData = Depends(get_current_auth_user_data)
):
    return create_example(request, current_user.user_id)
```

### Creating a DAO
```python
# nagi/apps/workspace/daos/example.py
from nagi.extensions.database import db
from nagi.apps.workspace.models import ExampleModel

def get_example_by_id(example_id: str) -> ExampleModel | None:
    return db.session.query(ExampleModel).filter(
        ExampleModel.id == example_id
    ).first()
```

### Creating a Service
```python
# nagi/apps/workspace/services/example.py
from nagi.apps.workspace.daos.example import get_example_by_id
from nagi.apps.workspace.exceptions import ExampleNotFound

def fetch_example(example_id: str):
    example = get_example_by_id(example_id)
    if not example:
        raise ExampleNotFound(f"Example {example_id} not found")
    return example
```

### Writing Tests
```python
# tests/test_workspace/test_services/test_example.py
import pytest
from nagi.apps.workspace.services.example import fetch_example
from nagi.apps.workspace.models import Workspace
from tests.factories.workspace import ExampleFactory

# Good: Using fixture when available
def test_fetch_workspace_example(workspace: Workspace):
    result = fetch_example(workspace.id)
    assert result.id == workspace.id

# Good: Using factory when you need custom values
def test_fetch_example_custom():
    example = ExampleFactory(name="custom-name", status="active")
    result = fetch_example(example.id)
    assert result.name == "custom-name"

# Bad: Using factory when a fixture exists and would work
def test_fetch_workspace_bad():
    workspace = WorkspaceFactory()  # Don't do this - use the workspace fixture instead
    result = fetch_example(workspace.id)
    assert result.id == workspace.id
```

### Creating a Backfill

Backfills are Temporal workflows for batch-processing database records. Use them for data migrations, healing scripts, or bulk updates.

```bash
# Create a new backfill from template
make backfill
# App (e.g., damn, intelligence, creative): intelligence
# Name (e.g., fix bin extensions): fix bin extensions
# -> Creates nagi/backfills/intelligence/fix_bin_extensions.py
```

This generates a backfill class you need to complete:

```python
class FixBinExtensionsBackfill(BaseBackfill):
    @property
    def model(self) -> type:
        return YourModel  # The SQLAlchemy model to query

    def base_query(self) -> Select[tuple[UUID]]:
        # Time range filters (>= start_time, < end_time) are applied automatically
        return select(self.model.id).where(
            self.model.some_field == "some_value",
        )

    def process_batch(self, item_ids: list[UUID]) -> tuple[int, int]:
        processed = 0
        failed = 0
        for item_id in item_ids:
            # Your processing logic here
            processed += 1
        db.session.flush()
        return processed, failed
```

**To run from Temporal UI:**
1. Go to Temporal UI (localhost:8080)
2. Click "Start Workflow"
3. Fill in:
   - Workflow Type: `BackfillWorkflow`
   - Task Queue: `standard`
   - Input:
     ```json
     {
       "backfill_class_path": "nagi.backfills.intelligence.fix_bin_extensions.FixBinExtensionsBackfill",
       "start_time": "2024-01-01T00:00:00Z",
       "end_time": "2024-01-31T00:00:00Z",
       "batch_size": 10,
       "sleep_between_batches_seconds": 1.0
     }
     ```

**To find your time range:**
```sql
SELECT MIN(created_at), MAX(created_at) FROM your_table WHERE your_conditions;
```
