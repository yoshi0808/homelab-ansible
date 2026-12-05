# quory 版上げ直前の可視集合(R6、2026-12-05)

状態: 証拠(Coordinator が dispatch で取得。状態を変えない確認)。判定は版上げ後の集合と合わせて Tester が行う。

取得時刻: 2026-12-05 13:26 JST。手段: `ssh quory-investigate semaphore-query <query> <n>`(guest token)。

## template(`template-list 200`)

59 件。id: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 15, 16, 17, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61

## schedule(`schedule-list 200`)

26 件。id: 1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27

## task(`task-time <id>`)

記録範囲: id 2090〜2132(43件、欠番なし。2133 は not found = 取得時点の最新が 2132)。**2089 以前は未確認。**

```
2090|SEMI-SAFE: Semaphore templates setup|playbooks/semaphore_templates_setup.yml|success|2026-12-02T19:00:01.075550455Z|2026-12-02T19:00:42.135115696Z
2091|SAFE: Authy healthcheck|playbooks/radius_healthcheck.yml|success|2026-12-02T20:30:01.074185643Z|2026-12-02T20:30:13.898310561Z
2092|SAFE: Monitoring healthcheck|playbooks/monitoring_healthcheck.yml|success|2026-12-02T20:35:01.033242318Z|2026-12-02T20:35:13.235306982Z
2093|SAFE: Proxmox healthcheck|playbooks/proxmox_healthcheck.yml|success|2026-12-02T20:40:01.044315439Z|2026-12-02T20:40:18.593145439Z
2094|SAFE: Proxmox hw check|playbooks/proxmox_hw_check.yml|success|2026-12-02T20:45:01.076898416Z|2026-12-02T20:45:17.277104258Z
2095|SAFE: Time sync check|playbooks/time_sync_check.yml|success|2026-12-02T20:50:01.076995765Z|2026-12-02T20:50:17.784036191Z
2096|SAFE: Recovery monitoring check|playbooks/recovery_monitoring_check.yml|success|2026-12-02T21:30:01.038168986Z|2026-12-02T21:30:10.523216815Z
2097|SEMI-SAFE: Proxmox running versions|playbooks/proxmox_running_versions.yml|success|2026-12-02T22:00:01.066544997Z|2026-12-02T22:00:28.929133353Z
2098|SEMI-SAFE: Semaphore db backup|playbooks/semaphore_db_backup.yml|success|2026-12-03T03:00:01.038909415Z|2026-12-03T03:00:24.273642666Z
2099|SAFE: Proxmox snapshot check|playbooks/proxmox_snapshot_check.yml|success|2026-12-03T09:00:01.042383806Z|2026-12-03T09:00:20.244259307Z
2100|SAFE: Deployment drift check|playbooks/deployment_drift_check.yml|success|2026-12-03T15:40:01.039251637Z|2026-12-03T15:40:55.751651012Z
2101|SEMI-SAFE: Ubuntu nightly|playbooks/ubuntu_nightly.yml|success|2026-12-03T18:30:01.042639593Z|2026-12-03T18:30:16.256703992Z
2102|SEMI-SAFE: Semaphore templates setup|playbooks/semaphore_templates_setup.yml|success|2026-12-03T19:00:01.03136653Z|2026-12-03T19:00:41.315252417Z
2103|SAFE: Authy healthcheck|playbooks/radius_healthcheck.yml|success|2026-12-03T20:30:01.036041188Z|2026-12-03T20:30:13.088852388Z
2104|SAFE: Monitoring healthcheck|playbooks/monitoring_healthcheck.yml|success|2026-12-03T20:35:01.041384452Z|2026-12-03T20:35:12.926318821Z
2105|SAFE: Proxmox healthcheck|playbooks/proxmox_healthcheck.yml|success|2026-12-03T20:40:01.039807146Z|2026-12-03T20:40:17.698642578Z
2106|SAFE: Proxmox hw check|playbooks/proxmox_hw_check.yml|success|2026-12-03T20:45:01.036939666Z|2026-12-03T20:45:14.27003214Z
2107|SAFE: Time sync check|playbooks/time_sync_check.yml|success|2026-12-03T20:50:01.040398892Z|2026-12-03T20:50:18.320291543Z
2108|SAFE: Recovery monitoring check|playbooks/recovery_monitoring_check.yml|success|2026-12-03T21:30:01.042326642Z|2026-12-03T21:30:10.717318084Z
2109|SEMI-SAFE: Proxmox running versions|playbooks/proxmox_running_versions.yml|success|2026-12-03T22:00:01.077277621Z|2026-12-03T22:00:29.036358467Z
2110|SEMI-SAFE: Semaphore db backup|playbooks/semaphore_db_backup.yml|success|2026-12-04T03:00:01.030185305Z|2026-12-04T03:00:22.84450836Z
2111|SEMI-SAFE: Codex update check|playbooks/codex_update_check.yml|success|2026-12-04T08:00:01.039020325Z|2026-12-04T08:00:24.92721408Z
2112|SAFE: Prometheus update check (check)|playbooks/prometheus_update_check.yml|success|2026-12-04T08:05:01.046971628Z|2026-12-04T08:05:20.360494099Z
2113|SAFE: Proxmox patch dryrun|playbooks/proxmox_patch_dryrun.yml|error|2026-12-04T08:30:01.079312191Z|2026-12-04T08:30:46.855567988Z
2114|SEMI-SAFE: Sophos trim|playbooks/sophos_trim.yml|success|2026-12-04T09:15:01.036863966Z|2026-12-04T09:15:15.167756642Z
2115|SEMI-SAFE: Unifi backup fetch|playbooks/unifi_backup_fetch.yml|success|2026-12-04T09:30:01.02822482Z|2026-12-04T09:30:29.956729597Z
2116|SAFE: Proxmox patch dryrun|playbooks/proxmox_patch_dryrun.yml|success|2026-12-04T10:22:11.288913279Z|2026-12-04T10:27:21.111489797Z
2117|SAFE: Deployment drift check|playbooks/deployment_drift_check.yml|success|2026-12-04T15:40:01.077691542Z|2026-12-04T15:40:54.405349739Z
2118|SEMI-SAFE: Ubuntu nightly|playbooks/ubuntu_nightly.yml|success|2026-12-04T18:30:01.034653735Z|2026-12-04T18:30:16.249863866Z
2119|SEMI-SAFE: Semaphore templates setup|playbooks/semaphore_templates_setup.yml|success|2026-12-04T19:00:01.04138531Z|2026-12-04T19:00:41.954179446Z
2120|SAFE: Authy healthcheck|playbooks/radius_healthcheck.yml|success|2026-12-04T20:30:01.028925161Z|2026-12-04T20:30:14.474339994Z
2121|SAFE: Monitoring healthcheck|playbooks/monitoring_healthcheck.yml|success|2026-12-04T20:35:01.041204992Z|2026-12-04T20:35:13.299361043Z
2122|SAFE: Proxmox healthcheck|playbooks/proxmox_healthcheck.yml|success|2026-12-04T20:40:01.085246471Z|2026-12-04T20:40:17.312132411Z
2123|SAFE: Proxmox hw check|playbooks/proxmox_hw_check.yml|success|2026-12-04T20:45:01.042957999Z|2026-12-04T20:45:14.747121393Z
2124|SAFE: Time sync check|playbooks/time_sync_check.yml|success|2026-12-04T20:50:01.0413611Z|2026-12-04T20:50:17.948170747Z
2125|UN-SAFE: Proxmox patch weekly full|playbooks/proxmox_patch_weekly_full.yml|success|2026-12-04T21:00:01.043563398Z|2026-12-04T21:32:11.450393322Z
2126|SAFE: Recovery monitoring check|playbooks/recovery_monitoring_check.yml|success|2026-12-04T21:30:01.019190386Z|2026-12-04T21:30:10.683716278Z
2127|SEMI-SAFE: Proxmox running versions|playbooks/proxmox_running_versions.yml|success|2026-12-04T22:00:01.040040524Z|2026-12-04T22:00:33.770187468Z
2128|UN-SAFE: Ubuntu vm full upgrade (apply)|playbooks/ubuntu_vm_full_upgrade.yml|success|2026-12-04T22:12:00.680158665Z|2026-12-04T22:13:35.123162847Z
2129|UN-SAFE: Ubuntu vm full upgrade (apply)|playbooks/ubuntu_vm_full_upgrade.yml|success|2026-12-04T22:17:03.420340621Z|2026-12-04T22:17:34.845387431Z
2130|UN-SAFE: Ubuntu vm full upgrade (apply)|playbooks/ubuntu_vm_full_upgrade.yml|success|2026-12-04T22:25:05.056114669Z|2026-12-04T22:26:17.587983943Z
2131|UN-SAFE: Ubuntu vm full upgrade (apply)|playbooks/ubuntu_vm_full_upgrade.yml|success|2026-12-04T22:29:31.383065524Z|2026-12-04T22:31:26.665915714Z
2132|SEMI-SAFE: Semaphore db backup|playbooks/semaphore_db_backup.yml|success|2026-12-05T03:00:01.042390209Z|2026-12-05T03:00:27.922792475Z
```
