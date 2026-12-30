"""Login for everyone: Livit admins go to /admin and clients to /panel."""

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from app.extensions import db
from app.panel_common import protect
from app.services.auth import (
    UserDataError,
    current_user,
    home_url,
    log_in,
    open_session,
    set_password,
    user_from_password_token,
)

bp = Blueprint("auth", __name__)
protect(bp)


@bp.route("/login", methods=["GET", "POST"])
def login():
    user = current_user()
    if user:
        return redirect(home_url(user))
    if request.method == "GET":
        return render_template("login.html", email="")
    email = request.form.get("email", "")
    user = log_in(email, request.form.get("password", ""))
    if user:
        return redirect(home_url(user))
    flash("El email o la contraseña no son correctos. Tras varios intentos hay que esperar 15 minutos.", "error")
    return render_template("login.html", email=email), 401


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/password/<token>", methods=["GET", "POST"])
def choose_password(token):
    """Let a user choose a password with the link that Livit gave them."""
    user = user_from_password_token(token)
    if user is None:
        flash("El enlace venció o ya se usó. Pedile uno nuevo al equipo de Livit.", "error")
        return render_template("password.html", user=None), 400
    if request.method == "POST":
        password = request.form.get("password", "")
        try:
            if password != request.form.get("repeated"):
                raise UserDataError("Las contraseñas no coinciden.")
            set_password(user, password)
        except UserDataError as error:
            flash(str(error), "error")
            return render_template("password.html", user=user), 400
        db.session.commit()
        open_session(user)
        return redirect(home_url(user))
    return render_template("password.html", user=user)
