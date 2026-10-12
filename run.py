import os

from flask import Flask
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from api.admin_routes import admin_bp
from api.student_routes import student_bp
from api.teacher_routes import teacher_bp
from api.driver_routes import driver_bp
from api.eta_engine import eta_bp
from api.contribution_engine import contrib_bp


def create_app() -> Flask:
    Config.validate()

    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)   # behind Render's proxy

    CORS(app, origins=Config.FRONTEND_ORIGINS, supports_credentials=True)

    app.register_blueprint(admin_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(teacher_bp)
    app.register_blueprint(driver_bp)
    app.register_blueprint(eta_bp)
    app.register_blueprint(contrib_bp)

    # Debug tooling: local only, never in production
    if os.getenv("ENABLE_DEBUG_ROUTES") == "1" and not Config.IS_PROD:
        from debug_engine import debug_bp
        app.register_blueprint(debug_bp)

    @app.get("/health")
    def health():
        return {"status": "ok"}, 200

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=(Config.FLASK_ENV == "development"))