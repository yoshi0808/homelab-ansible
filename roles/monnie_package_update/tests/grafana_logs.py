"""Synthetic journal fixtures; no host logs or environment-specific values."""

FEATURE_TOGGLES = (
    'logger=featuremgmt t=2026-01-01T00:00:00Z level=info msg=FeatureToggles '
    'provisioningFolderMetadata=true newPanelQueryErrorsUI=true'
)
PRIVATE_BODY = 'SYNTHETIC_PRIVATE_BODY'
PROVISION_ERROR = (
    'logger=provisioning.dashboard t=2026-01-01T00:00:00Z level=error '
    f'msg="Failed provisioning dashboard {PRIVATE_BODY}" path=/synthetic/dashboard.json'
)
PROVISION_WARN = (
    'logger=provisioning.stub level=warn '
    f'msg="Failed provisioning config error {PRIVATE_BODY}"'
)
JOURNAL_PREFIX = 'Jan 01 00:00:00 fixture grafana-server[123]: '
