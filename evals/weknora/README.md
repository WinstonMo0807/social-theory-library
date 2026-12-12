# WeKnora 中文原文独立试验

2026 年 12 月 13 日在 Mac 上取 [Tencent/WeKnora v0.9.1](https://github.com/Tencent/WeKnora/releases/tag/v0.9.1) 的独立源码副本，使用 Go 1.26.12 和 SQLite 内存库。只取三个包及测试依赖，不启动服务，不接 STL 数据、账户、文件、模型或外部推理。测试文件由书库侧提供，使用上游测试包的建库工具，不能放入正式书库运行路径。

## 复现

在独立临时目录解开指定版本源码。将 WEKNORA_TEMP 指向这份可以丢弃的副本，在本仓库根目录执行以下命令。

```bash
test -n "$WEKNORA_TEMP" && test -f "$WEKNORA_TEMP/go.mod" || exit 1
target="$WEKNORA_TEMP/internal/application/repository/retriever/sqlite/stl_local_test.go"
test ! -e "$target" || exit 1
cp evals/weknora/stl_local_test.go "$target"
cd "$WEKNORA_TEMP" || exit 1
go test -count=1 -tags sqlite_fts5 -p 2 -v ./internal/application/repository/retriever/sqlite ./internal/infrastructure/chunker ./internal/application/service/retriever
```

## 结果与边界

- 三包退出码 0。顶层 275 项通过，1 项仅在不含 FTS5 时适用，已跳过。上游最小内存夹具初始化时有 chunks 表缺失的兼容更新日志，未覆盖旧库迁移。编译器另有 Apple 平台 SQLite 扩展接口弃用警告。
- 本地新增合成测试把三页中文拆成 9 段，逐段以 Unicode 码点偏移回切，全部与分段内容一致。三个关键词的首位分别回到预先登记的模拟 PDF 第 18、19、20 页。另一个知识库含相同词的干扰段，限定库后未返回。
- 撤回第一版再写第二版，指定查询新旧两版时，关键词和固定二维向量两路都只返回第二版。向量为手工设定，仅测过滤和删除。
- 版本、页号和起止位置的对应表由试验代码维护。这里没有解析真实 PDF、生成段意或跨书 Wiki，也没有验证真实身份和权限同步、问答归属、模型召回或吞吐。保持独立，不切换书库检索。
