# 倾刻海外 · GitHub Actions 云端每日 5 篇自动出稿

本项目为账号 1「倾刻海外」的云端自动化版本，**电脑关机也可每天北京时间凌晨 05:00 自动运行**：
- 多榜扫描（海内外 ≥8 榜）→ 历史去重 → 5 篇真人手写原创干货正文（**AI 率严格 <5% + 明确观点 ≥3 句 + 骑墙词 0 + 反流水线差异化开篇**，不达标硬阻断绝不入箱）
- 封面 2.35:1（1536×654 → 900×383 零裁窗）与四格漫画底稿全程走 **Pollinations 云端生图 API**（`tongyi-mai/z-image-turbo` / `flux.1-schnell`，内置多模型与免费通道自动降级）
- 锁定 2026-12-13 标准版式（17px / 行高 2.0 / 左对齐 / 14 条可点往期链接 / 两处原生名片 / 无 emoji）
- 通过代理接口 `draft/add` 仅写入公众号草稿箱并执行 `draft/get` 回读校验（`published=false`，**绝不群发**）

## 首次启用只需 2 步

### 1. 配置 Repository Secrets
打开本私有仓库 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**，依次添加：

| Secret 名称 | 说明 |
|---|---|
| `POLLINATIONS_API_KEY` | Pollinations API 密钥（`sk_...`，同时支持文本与云端生图） |
| `WECHAT_1_APPID` | 账号 1 公众号 AppID（见本地 `aws.env`） |
| `WECHAT_1_APPSECRET` | 账号 1 公众号 AppSecret（见本地 `aws.env`） |
| `WECHAT_1_API_BASE` | 可选，默认 `https://wechat.aiworkskills.cn` |

### 2. 手动试跑 1 篇验证
打开仓库顶部 **Actions** → 左侧点 **倾刻海外每日5篇（云端凌晨5点定时）** → 右侧点 **Run workflow** → `count` 填 `1` → 点击运行即可验证全流程。之后每天北京时间 **凌晨 05:00（`cron: '0 21 * * *'`）** 会自动跑 5 篇。
