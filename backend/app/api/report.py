"""Reports of the earlier feed simulations, read-only (the feed simulation and its ReportAgent were removed in plan
phase 6; meeting simulation reports: api/meeting.py)."""
import os

from flask import jsonify, request, send_file

from . import report_bp
from ..services.report_manager import ReportManager
from ..utils.logger import get_logger

logger = get_logger('standardsim.api.report')


@report_bp.route('/<report_id>', methods=['GET'])
def get_report(report_id: str):
    report = ReportManager.get_report(report_id)
    if not report:
        return jsonify({"success": False, "error": f"Report not found: {report_id}"}), 404
    return jsonify({"success": True, "data": report.to_dict()})


@report_bp.route('/list', methods=['GET'])
def list_reports():
    reports = ReportManager.list_reports(simulation_id=request.args.get('simulation_id'),
                                         limit=request.args.get('limit', 50, type=int))
    return jsonify({"success": True, "data": [r.to_dict() for r in reports], "count": len(reports)})


@report_bp.route('/<report_id>/download', methods=['GET'])
def download_report(report_id: str):
    if not ReportManager.get_report(report_id):
        return jsonify({"success": False, "error": f"Report not found: {report_id}"}), 404
    md_path = ReportManager._get_report_markdown_path(report_id)
    if not os.path.exists(md_path):
        return jsonify({"success": False, "error": "no Markdown file for this report"}), 404
    return send_file(md_path, as_attachment=True, download_name=f"{report_id}.md")
