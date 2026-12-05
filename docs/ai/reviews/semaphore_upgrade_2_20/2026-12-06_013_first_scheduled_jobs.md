# 版上げ後の最初の定期ジョブ群(R6、2026-12-06)

状態: 証拠(Coordinator が dispatch で取得。状態を変えない確認)。判定は Tester が行う(R6 の表)。

手段: `ssh quory-investigate semaphore-query task-time <id>`(guest token)を 2133 から順に、not found になるまで。取得 2026-12-06 06:2x JST。

版上げ(2026-12-05 13:30)後に走ったジョブは 2133〜2141 の9件で、**すべて success**。2142 は not found。

```
2133|SAFE: Deployment drift check|playbooks/deployment_drift_check.yml|success|2026-12-05T15:40:01.040846628Z|2026-12-05T15:40:54.965700853Z
2134|SEMI-SAFE: Ubuntu nightly|playbooks/ubuntu_nightly.yml|success|2026-12-05T18:30:01.074419563Z|2026-12-05T18:30:17.452345393Z
2135|SEMI-SAFE: Semaphore templates setup|playbooks/semaphore_templates_setup.yml|success|2026-12-05T19:00:01.078221666Z|2026-12-05T19:00:42.351659501Z
2136|SAFE: Authy healthcheck|playbooks/radius_healthcheck.yml|success|2026-12-05T20:30:01.043226479Z|2026-12-05T20:30:13.393640361Z
2137|SAFE: Monitoring healthcheck|playbooks/monitoring_healthcheck.yml|success|2026-12-05T20:35:01.076147542Z|2026-12-05T20:35:13.608672222Z
2138|SAFE: Proxmox healthcheck|playbooks/proxmox_healthcheck.yml|success|2026-12-05T20:40:01.034230943Z|2026-12-05T20:40:18.730297395Z
2139|SAFE: Proxmox hw check|playbooks/proxmox_hw_check.yml|success|2026-12-05T20:45:01.029545913Z|2026-12-05T20:45:15.583277175Z
2140|SAFE: Time sync check|playbooks/time_sync_check.yml|success|2026-12-05T20:50:01.042117616Z|2026-12-05T20:50:19.880776209Z
2141|SEMI-SAFE: Cert renew|playbooks/cert_renew.yml|success|2026-12-05T21:00:01.082334473Z|2026-12-05T21:00:24.389209394Z
```

- `Deployment drift check`(2133)は `semaphore_templates` の token → resolve → read → reconcile を読み取りで流す(requirement 2.2)。
- `Semaphore templates setup`(2135)はカタログとの日次 reconcile で、管理者 token による template / schedule の読み取りと(差分があれば)書き込みを行う。

## まだ取れていないもの

- 版上げ後に最初に生じた失敗ジョブでの bundle 生成。`bundle-list` は版上げ前からの semaphore-1164 / 2086 / 2113 のみで、版上げ後の失敗ジョブはまだ無い。
