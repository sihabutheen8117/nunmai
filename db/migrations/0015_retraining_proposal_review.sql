ALTER TABLE monitoring_alert_evaluations
    ADD CONSTRAINT monitoring_alerts_proposal_organization_uq
        UNIQUE (proposal_id, organization_id);

COMMENT ON CONSTRAINT monitoring_alerts_proposal_organization_uq
    ON monitoring_alert_evaluations IS
    'Each embedded retraining proposal resolves to exactly one immutable alert evaluation.';
