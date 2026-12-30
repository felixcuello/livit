import importlib

import click
from flask import Flask, render_template, request
from sqlalchemy import text

from app.admin import bp as admin_bp
from app.api import api_error
from app.api import bp as api_bp
from app.client_panel import bp as client_panel_bp
from app.config import Config
from app.extensions import db, migrate
from app.login import bp as login_bp
from app.panel_common import register_helpers
from app.routes import bp
from app.services.samples import SAMPLES


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config.update(overrides or {})
    db.init_app(app)
    migrate.init_app(app, db)
    importlib.import_module("app.models")
    app.register_blueprint(bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(login_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(client_panel_bp)
    register_helpers(app)
    _register_cli(app)

    @app.context_processor
    def inject_samples():
        # Every page that renders the upload form (including the 413 page) lists the samples.
        return {"samples": SAMPLES}

    @app.errorhandler(413)
    def request_entity_too_large(_error):
        if request.path.startswith(f"{api_bp.url_prefix}/"):
            return api_error(413, "image_too_large", "La imagen supera el tamaño máximo permitido.")
        return (
            render_template(
                "detect.html",
                error="La imagen supera el tamaño máximo permitido.",
                threshold=app.config["DEFAULT_THRESHOLD"],
                objects=None,
                overlays=[],
                image_src=None,
                image_width=None,
                image_height=None,
            ),
            413,
        )

    return app


def _register_cli(app: Flask) -> None:
    """Register Flask CLI commands that must run inside an app context."""

    @app.cli.command("db-ping")
    def db_ping() -> None:
        """Confirm the app must reach MySQL with SELECT 1."""
        db.session.execute(text("SELECT 1"))
        print("database ok")

    @app.cli.command("seed")
    def seed() -> None:
        """Create sample products for every detector category (idempotent)."""
        from app.seeds import seed_products

        print(f"created {seed_products()} products")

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

    @app.cli.command("import-bercomat")
    def import_bercomat() -> None:
        """Import the curated Bercomat catalog products and their photos (idempotent)."""
        from app.services.bercomat import import_bercomat_products

        summary = import_bercomat_products()
        print(f"imported {summary['products']} products and {summary['images']} new photos")
        if summary["missing_skus"]:
            print(f"SKUs not found in the catalog: {', '.join(summary['missing_skus'])}")
        if summary["failed_images"]:
            print(f"photos that failed to download: {', '.join(summary['failed_images'])}")
        if summary["missing_skus"] or summary["failed_images"]:
            raise SystemExit(1)
