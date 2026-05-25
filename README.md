# edgehist

`edgehist` 是一个本地 Microsoft Edge 历史记录归档与检索 CLI。它会把 Edge 当前仍保存的 `History` SQLite 文件复制到临时目录解析，再增量写入自己的本地 SQLite 数据库，避免 Edge 只保留近三个月历史导致旧记录丢失。

默认归档数据库：

```text
%LOCALAPPDATA%\EdgeHistoryArchive\edge_archive.db
```

## 安装

在本目录运行：

```powershell
python -m pip install -e .
```

安装后可以直接使用：

```powershell
edgehist --version
```

不安装时也可以用：

```powershell
python -m edgehist --version
```

## 首次导入

```powershell
edgehist ingest
```

工具会自动发现：

```text
%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\History
%LOCALAPPDATA%\Microsoft\Edge\User Data\Profile *\History
```

Edge 正在运行时也可以导入，因为工具会先复制历史库，再读取复制件。归档数据库不会保存你的真实 Windows 用户目录路径。

## 检索

全文检索标题、URL、搜索词和下载路径：

```powershell
edgehist search "知识图谱"
edgehist search "openai" --since 2026-05-01
edgehist search "github" --type history --domain github.com --limit 30
```

查看最近访问：

```powershell
edgehist recent --days 7
```

按域名查看：

```powershell
edgehist domain github.com --limit 50
```

查看下载记录：

```powershell
edgehist downloads
```

查看统计：

```powershell
edgehist stats
```

打开结果：

```powershell
edgehist open H12
edgehist open D3
```

`H` 表示浏览历史，`S` 表示搜索词，`D` 表示下载记录。

## 定时任务

先查看将要执行的任务计划命令：

```powershell
edgehist schedule install --time 02:00 --dry-run
```

确认后安装每天凌晨 2 点自动导入：

```powershell
edgehist schedule install --time 02:00
```

查看任务：

```powershell
edgehist schedule status
```

删除任务：

```powershell
edgehist schedule remove
```

## 自定义数据库路径

所有命令都支持 `--db`：

```powershell
edgehist ingest --db D:\edge_archive\edge_archive.db
edgehist search "openai" --db D:\edge_archive\edge_archive.db
```

## 注意

- 只能归档 Edge 当前还没有删除的历史记录，已经被 Edge 清掉的旧记录无法恢复。
- 下载记录会保存本地文件路径。
- 第一版不加密数据库，建议把数据库保存在当前 Windows 用户自己的目录下。
