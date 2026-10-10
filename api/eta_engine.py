from flask import Blueprint

from utils import clock
from utils.responses import success, error
from utils.eta_helper import load_state, build_payload, BusStateError
from utils.decorators import member_required

eta_bp = Blueprint('eta_bp', __name__)


@eta_bp.route('/api/bus/chart/<string:bus_number>', methods=['GET'])
@member_required
def get_bus_eta(bus_number: str):
    now = clock.now()
    try:
        _, state = load_state(bus_number, now)
    except BusStateError as e:
        return error(message=e.message, status=e.status)
    return success(message="Fetched ETA successfully", data=build_payload(state, now))


@eta_bp.route('/api/bus-curr-info/<string:bus_number>', methods=['GET'])
@member_required
def get_bus_curr_info(bus_number: str):
    now = clock.now()
    try:
        _, state = load_state(bus_number, now)
    except BusStateError as e:
        return error(message=e.message, status=e.status)
    return success(message="Fetched ETA successfully", data=build_payload(state, now)["curr_info"])