"""
API routing module
"""

from flask import Blueprint

graph_bp = Blueprint('graph', __name__)
report_bp = Blueprint('report', __name__)
meeting_bp = Blueprint('meeting', __name__)

from . import graph  # noqa: E402, F401
from . import report  # noqa: E402, F401
from . import meeting  # noqa: E402, F401

