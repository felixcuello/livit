import importlib

import click
from flask import Flask, request
from sqlalchemy import text

from app.admin import bp as admin_bp
from app.api import api_error
from app.api import bp as api_bp
from app.catalog_api import bp as catalog_bp
from app.client_panel import bp as client_panel_bp
from app.config import Config
from app.embed import bp as embed_bp
from app.extensions import db, migrate
from app.login import bp as login_bp
from app.panel_common import register_helpers
from app.routes import bp
from app.site import bp as site_bp
from app.site import demo_bp

api_bp.register_blueprint(catalog_bp)


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config.update(overrides or {})
    db.init_app(app)
    migrate.init_app(app, db)
    importlib.import_module("app.models")
    app.register_blueprint(bp)
    app.register_blueprint(site_bp)
    app.register_blueprint(demo_bp)
    app.register_blueprint(embed_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(login_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(client_panel_bp)
    register_helpers(app)
    _register_cli(app)

    @app.errorhandler(413)
    def request_entity_too_large(error):
        if request.path.startswith(f"{api_bp.url_prefix}/"):
            return api_error(413, "image_too_large", "La imagen supera el tamaño máximo permitido.")
        return error.get_response()

    return app


def _register_cli(app: Flask) -> None:
    """Register Flask CLI commands that must run inside an app context."""

    @app.cli.command("db-ping")
    def db_ping() -> None:
        """Confirm the app must reach MySQL with SELECT 1."""
        db.session.execute(text("SELECT 1"))
        print("database ok")

    @app.cli.command("create-admin")
    @click.argument("email")
    @click.password_option(prompt="Password")
    def create_admin(email: str, password: str) -> None:
        """Create a Livit admin, or change the password of an existing one."""
        from app.services.auth import UserDataError, save_livit_admin

        try:
            created = save_livit_admin(email, password)
        except UserDataError as error:
            raise click.ClickException(str(error)) from error
        print("admin created" if created else "password changed")
