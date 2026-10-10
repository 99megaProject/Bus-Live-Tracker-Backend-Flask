from flask import Blueprint, request
from services.cache import Cache
from utils import clock
from utils.eta_helper import bus_cache_key
from utils.responses import success, error

debug_bp = Blueprint('debug_bp', __name__)


@debug_bp.route('/api/debug/clock', methods=['GET', 'POST', 'DELETE'])
def debug_clock():
    if request.method == 'POST':
        body = request.get_json(silent=True) or {}
        try:
            clock.set_sim(clock.parse_sim(body["time"]), float(body.get("speed", 1)))
        except (KeyError, ValueError) as e:
            return error(message=str(e), status=400)
    elif request.method == 'DELETE':
        clock.clear_sim()
    return success(data={"now": clock.now().isoformat(), "simulated": clock.is_simulated()})


@debug_bp.route('/api/debug/reset/<string:bus_number>', methods=['POST'])
def debug_reset(bus_number: str):
    Cache.delete(bus_cache_key(bus_number))   # add a delete() to your Cache wrapper if it lacks one
    return success(message="Bus state cleared")