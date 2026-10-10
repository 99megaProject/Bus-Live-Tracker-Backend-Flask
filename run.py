from flask import Flask
from flask_cors import CORS

from config import Config
from api.admin_routes import admin_bp
from api.student_routes import student_bp   # add as each role is built
from api.teacher_routes import teacher_bp
from api.driver_routes import driver_bp
from api.eta_engine import eta_bp
from api.contribution_engine import contrib_bp


import os
from debug_engine import debug_bp


def create_app() -> Flask:
    Config.validate()

    app = Flask(__name__)

    # Enable CORS for all domains, allowing cookies/credentials
    CORS(app, supports_credentials=True)
    # CORS(app, origins=["http://localhost:5173","http://10.133.200.19:5173"], supports_credentials=True)

    app.register_blueprint(admin_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(teacher_bp)
    app.register_blueprint(driver_bp)
    app.register_blueprint(eta_bp)
    app.register_blueprint(contrib_bp)

   

    if os.getenv("ENABLE_DEBUG_ROUTES") == "1":
        app.register_blueprint(debug_bp)



    @app.get("/health")
    def health():
        return {"status": "ok"}, 200

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=(Config.FLASK_ENV == "development"))
