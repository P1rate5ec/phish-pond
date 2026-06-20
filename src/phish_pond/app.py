from __future__ import annotations

from flask import Flask, Response, render_template, request, redirect

from .models import campaign_stats, record_event


PIXEL = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!"
    b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
    b"\x00\x02\x02D\x01\x00;"
)


def create_app(db_path: str) -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def dashboard():
        return render_template("dashboard.html", campaigns=campaign_stats(db_path))

    @app.get("/t/<token>.gif")
    def tracking_pixel(token: str):
        record_event(db_path, token, "opened", request.headers.get("User-Agent"), request.remote_addr)
        return Response(PIXEL, mimetype="image/gif", headers={"Cache-Control": "no-store"})

    @app.get("/c/<token>")
    def click_track(token: str):
        record_event(db_path, token, "clicked", request.headers.get("User-Agent"), request.remote_addr)
        return redirect("/training", code=302)

    @app.get("/training")
    def training():
        return render_template("training.html")

    return app

