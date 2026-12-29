"""Offline regression entry point. No project name, live intake or analysis commands."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

# Keep this explicit. Several legacy test_*.py entry points require an existing
# workbench or access to external services and must never run via discovery.
SUITES = """
support.test_support test_follow_replay test_fee_evidence test_identity_link
test_builder_grants test_origin_inputs test_origin_register test_disaster
test_intake_scope test_payment_review_integrity test_govern_scope test_deployment
test_smoke test_local_minutes test_transfer_forms test_asset_depth
test_cloud_boundaries test_payment_boundary test_local_boundaries test_release_vectors
test_ops_watch test_trace_acceptance test_phase7 test_sso_logout
test_research8 test_live_evidence test_payment_allocation test_form_templates
test_workflow19 test_claim_safeguards test_records19 test_intake_archive
test_trace_lifecycle test_http_gzip test_team_access test_filing_summary
test_board_demand test_govern_demand test_trace_demand test_warm_revision
""".split()


def main():
    root = Path(__file__).resolve().parent
    os.chdir(root)
    subprocess.run(['npm','--prefix','frontend','test'], check=True)
    subprocess.run(['npm','--prefix','frontend','run','check'], check=True)
    suite = unittest.defaultTestLoader.loadTestsFromNames(SUITES)
    result = unittest.TextTestRunner().run(suite)
    for test, reason in result.skipped:
        print('未运行', test.id(), reason, file=sys.stderr)
    if not result.wasSuccessful() or result.unexpectedSuccesses:
        return 1
    # The real blank layout is optional. Missing executable coverage of any
    # required safeguard (including the legacy .xls round trip) fails the gate.
    optional = 'test_form_templates.FormTests.test_blank_statement_layout'
    if any(test.id()!=optional or os.getenv('ZR_BLANK_FORM_FIXTURE') for test,_ in result.skipped):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
