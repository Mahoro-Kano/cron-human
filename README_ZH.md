# cron-human

[English](README.md)

**cron-human** 是一个面向开发和运维人员的命令行工具：把定时规则翻译成自然语言、跨时区计算未来触发时间、把自然语言描述转换成 Cron 表达式，并审计 crontab 与 GitHub Actions workflow 文件。

- 纯 Python 3.9+ 标准库实现，**零运行时依赖**（无需 PyYAML）。
- 标准 5 段 Cron：`*`、`*/n`、区间、`a-b/n`、列表、月份名（`JAN`-`DEC`）、星期名（`SUN`-`SAT`），`0`/`7` 均表示周日。
- 宏：`@yearly`、`@annually`、`@monthly`、`@weekly`、`@daily`、`@midnight`、`@hourly`、`@reboot`。
- 遵循标准 Vixie cron 语义：当“日”和“星期”两个字段都被限定时，满足**任一**条件即触发。
- 支持英文和简体中文输出（`--lang en|zh`）。
- 基于 `zoneinfo` 的时区转换，正确处理夏令时切换和闰日。
- 所有命令均支持 `--json` 输出。

## 安装

```bash
pip install cron-human          # 发布到 PyPI 后
# 或在源码目录中：
pip install .
```

不安装直接运行：

```bash
PYTHONPATH=src python3 -m cron_human --help
```

## 快速开始

```bash
cron-human explain "0 9 * * 1-5" --lang zh
# 每周一至周五 09:00 执行

cron-human next "0 9 * * 1-5" --tz Asia/Shanghai -n 3
cron-human from-text "工作日每天9点"
cron-human audit examples/
```

## 子命令

### `explain` —— 解释定时规则

```text
cron-human explain <表达式或文件> [--lang en|zh] [--json]
```

```bash
$ cron-human explain "0 9 * * 1-5"
At 09:00, Monday through Friday

$ cron-human explain "0 9 * * 1-5" --lang zh
每周一至周五 09:00 执行

$ cron-human explain "@daily" --json
$ cron-human explain examples/sample.crontab --lang zh
$ cron-human explain examples/github-workflow.yml --lang zh
```

GitHub Actions 的 schedule 始终按 UTC 计算，文件输出中会以 `[UTC]` 标注。

### `next` —— 计算未来触发时间

```text
cron-human next <表达式> [-n/--count 5] [--tz 时区] [--source-tz 时区] [--after ISO时间] [--json]
```

- `--source-tz`（别名 `--from-tz`）：Cron 表达式的计算时区（默认 `UTC`，与 GitHub Actions 一致）。
- `--tz`：结果展示时区（默认与计算时区相同）。
- `--after`（别名 `--now`）：ISO-8601 起始时间，便于确定性测试与分析；不带时区的值按计算时区解释。
- 夏令时“拨快”时不存在的本地时间会被跳过；“拨慢”时重复出现的本地时间会列出两次。

```bash
$ cron-human next "0 9 * * 1-5" -n 3 --tz Asia/Shanghai --after 2026-12-17T00:00:00Z
Expression: 0 9 * * 1-5  (At 09:00, Monday through Friday)
Evaluated in: UTC; shown in: Asia/Shanghai
 1. 2026-12-17 17:00:00 CST+0800 Thursday  (source: 2026-12-17 09:00 UTC)
 2. 2026-12-18 17:00:00 CST+0800 Friday  (source: 2026-12-18 09:00 UTC)
 3. 2026-12-21 17:00:00 CST+0800 Monday  (source: 2026-12-21 09:00 UTC)

$ cron-human next "0 0 29 2 *" -n 3 --after 2026-01-01 --json
```

### `from-text` —— 自然语言转 Cron

```text
cron-human from-text <描述> [--lang en|zh] [--json]
```

```bash
$ cron-human from-text "every weekday at 9am"
0 9 * * 1-5

$ cron-human from-text 每周一和周五下午6点 --lang zh
0 18 * * 1,5

$ cron-human from-text "每 15 分钟" --json
```

支持的模式包括：每 N 分钟/小时、每小时的第 M 分钟、每天某个时间（支持 am/pm 以及 早上/下午/晚上/凌晨）、工作日、周末、指定星期及多个星期、每月第 D 天、每年某月某日，以及午夜、中午、每天、每周、每月等简写。

JSON 输出包含 `cron`、`explanation`、`explanation_en`、`explanation_zh`、`confidence` 和匹配到的 `pattern`。

### `audit` —— 审计定时任务

```text
cron-human audit <路径...> [--min-interval 5] [--window-hours 24] [--after ISO时间] [--strict] [--json]
```

路径可以是 crontab 文件、workflow 文件、`.github/workflows` 目录或项目目录（会自动发现 crontab 与 `.github/workflows/*.yml|yaml`）。

| 代码 | 级别 | 含义 |
| --- | --- | --- |
| `syntax-error` | error | 字段数量错误、数值越界、步长/区间非法、未知宏 |
| `never-fires` | error | 不可能的日期，如 `0 0 30 2 *`（2 月 30 日） |
| `path-not-found` | error | 指定路径不存在 |
| `high-frequency` | warning | 每分钟运行，或间隔小于等于 `--min-interval` 分钟（GitHub Actions 的 schedule 最短间隔为 5 分钟） |
| `overlap` | warning | 两个任务在模拟窗口内的同一分钟触发 |
| `unquoted-cron` | warning | workflow 中的 `cron:` 值未加引号 |
| `dom-dow-or`、`reboot`、`no-schedule` | info | 语义提示 |

退出码：`0` 无错误；`1` 发现错误（或使用 `--strict` 时发现警告）；`2` 用法或输入错误。

```bash
cron-human audit examples/sample.crontab
cron-human audit .github/workflows --window-hours 168
cron-human audit examples --json
```

注意：重叠检测假定所有任务在同一时区（UTC）下计算。已被标记为高频的任务只与其他高频任务比较，以保持报告简洁。

### 全局选项

- `--version` 显示版本号。
- `--json` 可以放在子命令之前或之后。

## 示例

参见 [`examples/`](examples/)：`sample.crontab`、`github-workflow.yml` 和 `release.yml`。

## 开发

```bash
python3 -m unittest discover -s tests -v
```

参见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[MIT](LICENSE) © 2026 cron-human contributors
