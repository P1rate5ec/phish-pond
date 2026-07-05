from __future__ import annotations

import re

from flask import Flask, Response, redirect, render_template, request

from .models import campaign_stats, record_event


# A 1x1 transparent GIF served by the tracking endpoint.
PIXEL = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!"
    b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
    b"\x00\x02\x02D\x01\x00;"
)

# Tokens are uuid4().hex — exactly 32 lowercase hex chars. Validating shape at
# the edge means a scanner spraying junk paths never reaches a DB lookup, and
# keeps obviously-bogus values out of the query path entirely.
_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")


def create_app(db_path: str) -> Flask:
    app = Flask(__name__)

    @app.after_request
    def security_headers(response: Response) -> Response:
        # This app renders operator-controlled training pages and serves a pixel;
        # it takes no user input into markup, but these headers are cheap defense.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.get("/")
    def dashboard():
        return render_template("dashboard.html", campaigns=campaign_stats(db_path))

    @app.get("/t/<token>.gif")
    def tracking_pixel(token: str):
        # Always return the pixel (even for unknown tokens) so the response is
        # indistinguishable — we don't leak which tokens are valid.
        if _TOKEN_RE.match(token):
            record_event(db_path, token, "opened", request.headers.get("User-Agent"), request.remote_addr)
        return Response(PIXEL, mimetype="image/gif", headers={"Cache-Control": "no-store"})

    @app.get("/c/<token>")
    def click_track(token: str):
        if _TOKEN_RE.match(token):
            record_event(db_path, token, "clicked", request.headers.get("User-Agent"), request.remote_addr)
        # Redirect target is a fixed internal route — never reflect user input here.
        return redirect("/training", code=302)

    @app.get("/training")
    def training():
        return render_template("training.html")

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app
