# Release v1.1.0 Preparation Audit Report (Issue #37)

- **Branch**: `release/v1.1-prep` (cut from `main` @ `f4fcaf1`)
- **Auditor**: Neon（只出审计报告与清单，不改业务代码、不删分支、不改仓库设置、不推 tag）
- **Audit Scope**: `R5-1`（全历史/全分支密钥扫描）、`R5-2`（个人信息与提交邮箱扫描）、`R5-3`（全量远程分支清单）、`R1-9`（算法与数据来源审计草稿 [`docs/PROVENANCE.md`](../PROVENANCE.md)）

---

## 一、Issue #37 审计条目状态表

| ID | 状态 | 验收方式 | 结果 |
|---|---|---|---|
| **R1-1** | `DONE` | 核对 `LICENSE` 版权行及四语言 README 一致性 | 已更新 `LICENSE` 为 `Copyright (c) 2026 Ceph-learner and ListenScope contributors`，四语言 README 许可证段一致。 |
| **R1-2** | `DONE (NEEDS_TARGET)` | Linux Core `pip-licenses` + `importlib.metadata` 依赖树生成 `THIRD_PARTY_NOTICES.md`，Windows 专属包按 PyPI 元数据补录 | 已生成 [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md)（含 Qt/PySide6 LGPL-3.0、`soxr` LGPL-2.1-or-later、`certifi` MPL-2.0 提示及可替换说明）；`proc-tap`/`pycaw`/`comtypes`/`PyAudioWPatch`/`winrt-*` 标注 `待 Windows 构建核对`。 |
| **R1-3** | `DONE (NEEDS_TARGET)` | 检查 `packaging/listenscope_core.spec` 与 `.github/workflows/release-windows.yml` | 已将 `LICENSE`、`THIRD_PARTY_NOTICES.md`、`ACKNOWLEDGMENTS.md`、`licenses/` 加入 spec 与 Windows release 打包前置步骤（实际 ZIP/EXE 产物待 Windows CI 核验）。 |
| **R1-4** | `DONE` | 核对 `release-windows.yml` 与四语言 README | 确认 Core 发行包不内置 FFmpeg；已在四语言 README 与 `THIRD_PARTY_NOTICES.md` 注明「FFmpeg 由用户自行安装或选用」。 |
| **R1-5** | `DONE` | 核对 `ACKNOWLEDGMENTS.md` 与四语言 README | 已写明仓库与发行包不含模型权重，各模型遵循各自许可证与条款，需用户自行核对。 |
| **R1-6** | `DONE` | `rg` 扫描 `qfluentwidgets`/`FluentWindow`/`SettingCardGroup` + 核对 `ui/assets/settings/LICENSE.txt` | 0 处复制 GPL 代码；Lucide 许可证保留于 `ui/assets/settings/LICENSE.txt` 与 `licenses/ISC-Lucide.txt`。 |
| **R1-7** | `DONE` | 检查四语言 README 免责声明 | 四语言 README 均已补齐无关联、仅捕获本机播放输出不绕过 DRM、版权自负及按原样提供免责声明。 |
| **R1-8** | `DONE` | 比对 `ACKNOWLEDGMENTS.md` 修改前后内容 | 完整保留原有致谢内容，补充 Temperley (1999)/Shaath/Albrecht 引用及模型权重条款说明。 |
| **R1-9** | `DONE` | `analysis/key_detection.py` 更名 + A-BENCH / `realistic_mix` / `test_key_detection_accuracy.py` 前后对比 + 定稿 `docs/PROVENANCE.md` | `"keyfinder"` 已更名为 `"temperley1999"`（保留别名）；`algo_benchmark.py` 与 `realistic_mix.py` 前后 `diff -u` 完全一致，`test_key_detection_accuracy.py` 5 passed；`docs/PROVENANCE.md` 已定稿。 |
| **R1-10** | `DONE` | 检查四语言 README 商标声明 | 四语言 README 均已补齐 QQ 音乐、Cubase、NVIDIA/RTX、Windows 商标归属与无关联声明。 |
| **R2-1** | `DONE` | 核对 `core/updater.py` 版本检查实现与离线 mock 单元测试 | 已在 PR `#66`（合并提交 `dfd08ea`）实现 GitHub Releases 最新版本检查、语义化版本比较、`User-Agent`、5 s 超时、后台线程执行、默认 24 h 节流、prerelease 开关与 schema 2 追加字段；离线失败静默记日志。 |
| **R2-2** | `DONE` | 核对更新提示横幅/对话框 UI、四语言 i18n 与测试 | 已在 PR `#66`（`dfd08ea`）及 PR `#106`（`5d130e1`）实现新版本提示界面与发布说明渲染，提供「立即安装更新并重启 / 稍后 / 跳过此版本」选项并完成 zh/en/ko/ja 四语覆盖。 |
| **R2-3** | `DONE` | 核对下载资产匹配、断点续传、镜像回退与 `SHA256SUMS.txt` 校验 mock 测试 | 已在 PR `#66`（`dfd08ea`）实现安装版/便携版资产匹配、下载至 `workspace_outputs/updates/`、取消/进度与 `SHA256SUMS.txt` 强校验及镜像前缀回退；并在 PR `#98`（`cb8361e`，修复 Issue `#97`）补充 `release-assets.githubusercontent.com` 重定向白名单。 |
| **R2-4** | `DONE` | 核对 `scripts/installer.iss` 与 `launch_installer_update()` 实现及测试 | 已在 PR `#68`（`27ef968`）为 `scripts/installer.iss` 补充 `CloseApplications=yes`、AppMutex 检测与静默升级退出并保留 `exports\`；在 PR `#106`（`5d130e1`，修复 Issue `#105`）增加 `/LAUNCHAPP` 条件自启，确保安装版升级完成后自动拉起新版。 |
| **R2-5** | `DONE` | 临时目录便携版结构与失败回滚 mock 测试 + Windows 冻结模式校验 | 已在 PR `#68`（`27ef968`）实现独立便携版更新脚本（等待主进程退出→备份→替换→保留 `settings.json`/`exports/`/`workspace_outputs/`/`runtime/ai`/`m/`/`.venv-*`/`tools/ffmpeg`/`logs/`→失败回滚→重启）；在 PR `#106`（`5d130e1`，修复 Issue `#105`）显式传入 `CREATE_NO_WINDOW` 修复冻结版静默退出问题；同期 PR `#95`（`191a036`）完成发布前环回设备启动重试与稳定性加固。 |
| **R2-6** | `DONE` | 核对域名白名单、隐私声明与四语言 README 校验说明 | 已在 PR `#66`（`dfd08ea`）与 PR `#98`（`cb8361e`，Issue `#97`）限制更新仅访问 `api.github.com`、`github.com`、`objects.githubusercontent.com`、`release-assets.githubusercontent.com` 及用户配置镜像，不上传任何数据；四语言 README 与 `PRIVACY.md` 已注明无签名 SmartScreen 提示及 `SHA256SUMS.txt` 校验方式。 |
| **R2-7** | `DONE` | Windows 11 目标机多轮真实在线升级实测（安装版与便携版） | 已在目标机完成 `v1.1.0-rc.1 → v1.1.0-rc.2`、`v1.1.0-rc.3 → v1.1.0` 及 `v1.1.0 → v1.1.1` 多轮真实升级实测（覆盖安装版静默升级自启与便携版覆盖保留用户数据），实测中暴露的 `#97`/`#98` 与 `#105`/`#106` 均已修复并复测闭环。 |
| **R3-1** | `DONE` | 检查 `README.md`、`README.en.md`、`README.ja.md`、`README.ko.md` | 四语言 README 已按 12 段结构重排，语气谦虚，仅列已实测功能，截图位置留 `TODO` 占位（待 #42 合并）。 |
| **R3-2** | `DONE` | `rg` 检查 `docs/` 硬编码旧版本号 | 已移除 `docs/ARCHITECTURE.md`（`0.2.1`）与 `docs/DEVELOPMENT.md`（`0.2.4`）硬编码，统一引用 `pyproject.toml`。 |
| **R3-4** | `DONE` | 检查社区治理与模板文件 | 已更新 `CONTRIBUTING.md`，新增 `CODE_OF_CONDUCT.md`、`SECURITY.md`、`CHANGELOG.md`、YAML Issue 表单与 `PULL_REQUEST_TEMPLATE.md`。 |
| **R3-5** | `DONE` | `rg` 扫描内部文档个人路径与凭据 + README 说明 | 无真实个人路径或凭据；已在四语言 README 说明 `AGENTS.md`/`docs/review/` 等协作文件用途。 |
| **R3-6** | `DONE` | 检查用户文档与双语覆盖 | 已新增中英双语 [`docs/USER_GUIDE.md`](../USER_GUIDE.md)/[`.en.md`](../USER_GUIDE.en.md)、[`docs/FAQ.md`](../FAQ.md)/[`.en.md`](../FAQ.en.md)、[`docs/GLOSSARY.md`](../GLOSSARY.md)/[`.en.md`](../GLOSSARY.en.md)。 |
| **R3-7** | `DONE` | 检查开发者文档与配置 | 已更新 `docs/DEVELOPMENT.md` 与 `CONTRIBUTING.md`（含 AI 辅助开发说明），新增 [`docs/TESTING.md`](../TESTING.md)、[`docs/I18N.md`](../I18N.md)、[`ROADMAP.md`](../../ROADMAP.md)、[`.editorconfig`](../../.editorconfig)。 |
| **R3-8** | `DONE (ACTION FOR OWNER)` | 检查 `.github/` 配置文件与操作指南 | 已新增 YAML Issue 表单、`PULL_REQUEST_TEMPLATE.md`、`CODEOWNERS`、`dependabot.yml`、`PRIVACY.md`、`SUPPORT.md`；仓库网页设置已写入 [`REPO_SETTINGS_GUIDE.md`](REPO_SETTINGS_GUIDE.md) 待主人操作，未改动任何仓库设置。 |
| **R4-1** | `DONE` | 核对版本号源、HUD、`CHANGELOG.md` 与 `tests/test_release_prep_v110.py` | 已在 PR `#103`（合并提交 `3868dd2`）统一 `pyproject.toml`、`scripts/installer.iss`、`core/version.py`、HUD 与四语言 README 版本为 `1.1.0` 并定稿 `CHANGELOG.md`（后续 PR `#107` / `eddd87d` 同步发布 `1.1.1`）。 |
| **R4-2** | `DONE` | 核对 `.github/workflows/release-windows.yml` SHA 锁定、`env` 传参及产物哈希 | 已在 PR `#69`（`2d86627`）、PR `#93`（`47faba8`）及 PR `#103`（`3868dd2`）按 Phase 1 E20 完成加固：Actions 全量按 commit SHA 锁定，输入参数通过 `env` 传入，发布产物附 `SHA256SUMS.txt` 与校验说明。 |
| **R4-3** | `DONE` | 核对仓库主人授权与 GitHub Releases 正式发行记录 | 经仓库主人明确授权后推送 `v1.1.0` 标签并正式发布 [`v1.1.0`](https://github.com/Ceph-learner/ListenScope/releases/tag/v1.1.0)（随后发布修复更新体验的 [`v1.1.1`](https://github.com/Ceph-learner/ListenScope/releases/tag/v1.1.1)）。 |
| **R5-1** | `AUDITED (CLEAN)` | 遍历 `git rev-list --objects --all` 共 1,737 个唯一对象（覆盖全 39 个远程分支与全部 tag），匹配 PAT / AWS / Google / OpenAI / Slack / Private Key 及 `.env`/`.pem`/`.key` | **0 个密钥命中**，**0 个敏感文件名**。 |
| **R5-2** | `AUDITED (ACTION FOR OWNER)` | 全历史 `git log --all` 作者邮箱汇总 + `HEAD`/`archive/internal-docs`/全历史 1,737 对象路径与邮箱扫描 | `HEAD` 与全历史文件 **0 处真实个人 Windows 路径**（仅有 `tests/test_review_phase1.py` 的合成占位 `C:\Users\Alice` 及 `archive/internal-docs` 中云端沙盒 `/home/antigravity`）；但 **Git 提交历史中有 39 次提交包含主人个人 Gmail 邮箱**（含 GitHub merge commit），需主人按 R1-11 操作启用 GitHub noreply 隐私设置并决定是否接受历史记录。 |
| **R5-3** | `AUDITED (AWAITING OWNER)` | 统计 `origin` 全部 39 个远程分支与 `origin/main` 合并关系 | 共 39 个远程分支：**建议删除 25 个已合并分支**、**必须保留 4 个**（`main` + 3 个 `backup/*`）、**待主人审查决定 10 个**（1 个 `archive/internal-docs` + 1 个活跃 `feature/ui-polish-p2e` + 8 个历史未合并 `design/*`/`feature/*`/`fix/*`）。 |
| **R6-1** | `DONE` | 核对 GitHub Project #2 状态列与卡片配置 | 已建立公开项目看板 [ListenScope Roadmap (Project #2)](https://github.com/users/Ceph-learner/projects/2)（`PVT_kwHOFRRsMM4Btczv`），配置 `Backlog` / `Next` / `In progress` 状态列（Phase 3 收尾时追加 `Done` 列）。 |
| **R6-2** | `DONE` | 核对 `#33` 与子 Issue `#71`–`#90` 清单及标签 | 已将 `#33` 拆分为 20 个独立 Phase 3 子 Issue（`#71`–`#90`），逐项注明背景、验收标准与涉及文件并加标签；`#33` 保留作总目录（Phase 3 全部完成后已关闭）。 |
| **R6-3** | `DONE` | `gh label list` 核对仓库标签体系 | 已建立完整仓库标签体系（当前共 18 个标签，涵盖 `bug`、`enhancement`、`good first issue`、`help wanted`、`algorithm`、`ui`、`i18n`、`windows-only`、`docs`、`release`、`accessibility`、`dependencies`、`github_actions`、`python` 等）。 |

---

## 二、R5-1｜全历史与全分支密钥扫描详情

- **扫描范围**：`git fetch origin '+refs/heads/*:refs/remotes/origin/*'` 拉取全部 39 个远程分支与全部 tag，扫描 `git rev-list --objects --all` 去重后的 **1,737 个文本对象**。
- **检测规则**：GitHub Token（`ghp_` / `github_pat_` / `gho_` / `ghu_` / `ghs_` / `ghr_`）、AWS Access Key（`AKIA...`）、Google API Key（`AIza...`）、OpenAI Key（`sk-...`）、Slack Token（`xox[baprs]-...`）、PEM/OpenSSH 私钥头（`-----BEGIN ... PRIVATE KEY-----`），以及 `.env` / `.env.*` / `.pem` / `.key` / `.p12` / `.pfx` 文件名。
- **扫描结果**：**0 处密钥命中，0 个敏感文件**。
- **建议（R5-4）**：公开仓库前在 GitHub 网页开启 **Secret scanning** 与 **Push protection** 作为持续防线（本机亦可补跑一次 `gitleaks detect --source . --log-opts="--all"` 二次复核）。

---

## 三、R5-2 & R1-11｜个人信息与提交邮箱扫描详情

1. **当前 `HEAD`（`f4fcaf1`）跟踪文件**：
   - `C:\Users\` / `/home/` / `/Users/`：**0 处真实个人路径**（仅 `tests/test_review_phase1.py:174,177` 中测试占位符 `C:\Users\Alice`）。
   - 非 noreply 个人邮箱：**0 处命中**。
2. **全历史 1,737 个对象（含全部 `backup/*` 与 `archive/internal-docs`）**：
   - 真实 Windows 用户名路径（`C:\Users\<real>`）：**0 处命中**。
   - `origin/archive/internal-docs` 的归档 `docs/HANDOFF.md:89,134` 含 2 处云端沙盒路径 `/home/antigravity/.venv_test/bin/python`（非主人本机路径）。
3. **Git 提交作者邮箱（`git log --all`）**：
   - `Antigravity <noreply@github.com>`：69 次
   - `Ceph-learner <353659952+Ceph-learner@users.noreply.github.com>`：65 次
   - `Codex <codex@users.noreply.github.com>`：49 次
   - `Ceph-learner <p***@gmail.com>`（主人主 Gmail 邮箱）：**39 次**（包含通过 GitHub 网页 / `gh pr merge` 产生的 merge commit）
4. **给主人的隐私保护操作说明（R1-11）**：
   - 打开 GitHub → **Settings → Emails**，勾选 **Keep my email addresses private** 与 **Block command line pushes that expose my email**；
   - 本机执行 `git config --global user.email "353659952+Ceph-learner@users.noreply.github.com"`；
   - 历史中的 39 次提交在不改写历史（不 `force push`）的前提下无法抹去，公开前请主人确认是否接受。

---

## 四、R5-3｜全量 39 个远程分支清理清单（待主人确认后执行）

> **统计汇总**：总计 **39** 个远程分支（另加本审计分支 `release/v1.1-prep`）：
> - **建议删除（已合并至 `main`）**：**25** 个
> - **必须保留（`main` + `backup/*`）**：**4** 个
> - **需主人审查/活跃保留**：**10** 个（`archive/internal-docs` 1 个 + 当前活跃 `feature/ui-polish-p2e` 1 个 + 历史未合并 `design/*`/`feature/*`/`fix/*` 8 个）

| 分类 | 数量 | 处置建议 | 分支列表 |
|---|---|---|---|
| **主分支** | 1 | **保留** | `main` |
| **规则保护备份（`backup/*`）** | 3 | **必须保留**（`AGENTS.md` 禁止删除） | `backup/phase0-10-audit`、`backup/phase0-13-audit3`、`backup/phase0-phase1` |
| **内部文档归档（`archive/*`）** | 1 | **主人审查决定**（保留 / 迁至私有库 / 删除） | `archive/internal-docs`（含历史交接草稿与云端路径 `/home/antigravity`） |
| **当前活跃开发分支** | 1 | **暂保留**（待 #42 合并后删除） | `feature/ui-polish-p2e`（`+2`） |
| **已合并至 `main` 的历史分支** | **25** | **建议删除** | `docs/ai-memory-audit`、`feat/key-detection-upgrade`、`feature/appearance-presets`、`feature/live-playback-diagnostics`、`feature/settings-categories`、`fix/ab-playback-diagnostics`、`fix/continuous-import-resampling`、`fix/cuda-wheel-preflight`、`fix/live-loopback-feedback`、`fix/live-output-overwrite-diagnostics`、`fix/live-output-ring`、`fix/live-practice-reliability`、`fix/live-rtf-hop-timing`、`fix/offline-stem-seams`、`fix/review-p2a-engine`、`fix/review-p2b-algo`、`fix/review-p2c-ui`、`fix/review-p2d-windows`、`fix/review-phase1`、`fix/review-ub34-waveform`、`fix/single-stem-midi-output`、`fix/stem-analysis-workflow`、`fix/synthetic-audio-audit`、`fix/ui-ux-polish-v1`、`perf/live-output-callback` |
| **历史未合并分支（`design/*` / `feature/*` / `fix/*`）** | **8** | **主人逐一确认**（部分可能已通过 squash 合并或废弃） | `design/layout-review-20261117`（`+1`）、`design/realtime-analysis-review`（`+2`）、`feature/ab-zero-crossing`（`+2`）、`feature/chord-practice-midi-audition`（`+2`）、`feature/drum-audition`（`+3`）、`feature/drum-midi-export`（`+2`）、`feature/local-chord-practice`（`+2`）、`fix/help-hover-startup-flash-and-bootstrap`（`+3`） |

> 另注：仓库含 2 个备份 tag（`phase0-10-audit-backup`、`phase0-phase1-backup`），按 `AGENTS.md` 规则**保留**。
