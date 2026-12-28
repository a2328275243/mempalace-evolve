# 深度重排（deep）

当多个候选含有相同关键词、指代却不同时，可选用 `deep`。普通混合检索先按向量相似性和 BM25 召回，融合后结合文字覆盖、型号、时效等信号排序。深度模式根据候选分差，取前 4、6、8 或 12 条正文分别与问题组成文本对，交给多语交叉编码器判断相关性。候选不足时只比较现有记录。未进入候选集的记忆无法通过此步骤找回。

## 启用

Windows v0.5.1 完整版的安装包和免安装包均内置模型。Lite 省去这个模型，桌面隐藏深度选项，接口调用会回退到智能混合。通过源码运行时，可在仓库根目录使用以下命令单独准备模型。只有第一条命令需要联网，应用运行时不会自动下载重排模型或向模型提供方发送记忆。

```sh
python tools/fetch_reranker.py --output package/v0.5.1/ce-model
python tools/fetch_reranker.py --output package/v0.5.1/ce-model --verify-only
```

启动客户端前，设置 `MEMPALACE_RERANKER_DIR` 指向该目录。中文语义召回模型独立配置，详见 [BGE 模型说明](chinese-model.md)。

PowerShell

```powershell
$env:MEMPALACE_RERANKER_DIR = (Resolve-Path package/v0.5.1/ce-model).Path
```

Bash

```sh
export MEMPALACE_RERANKER_DIR="$PWD/package/v0.5.1/ce-model"
```

退出仍在使用旧环境的客户端，等待原共享服务关闭，再重新启动。未配置重排目录、摘要验证失败、显式设置 `MEMPALACE_EMBEDDING_BACKEND=hash` 或运行时推理失败时，深度模式保留混合检索的顺序。

## 比较范围与缓存

前 12 条之中与首条混合分相差不超过 0.055 的记录达到 9 条时复核 12 条，达到 4 条时复核 8 条。其余情况下，首条领先第二条超过 0.15 时复核 4 条，否则复核 6 条。前缀以外的顺序保持不变。

单个索引在进程内缓存最多 128 组推理分值，按模型、问题和有序候选正文的摘要区分。查询或内容变化后会重新计算。可通过 `pair_count` 和 `pair_cache_hit` 查看本次复核范围及是否复用分值。

## 如何读分数

完整检索可调用 `palace.recall("苹果手机怎么重启？", mode="deep", limit=5)`。要单独验证模型，可运行以下脚本。它只处理两条示例文本。

```python
from mempalace_evolve.core.cross_encoder import get_reranker

model = get_reranker()
if model is None:
    raise RuntimeError("请检查重排模型目录和文件完整性。")
scores = model.score("苹果手机怎么重启？", ["长按苹果手机侧键直到出现关机滑块。", "苹果低温保鲜。"])
print(model.name, scores)
```

- `score` 以原输入顺序返回原始 logit。相同问题的候选中，数值越大表示模型判断越相关。负分也可能是本次最相关的结果。分数没有经过概率校准，不应用作跨问题的固定置信阈值。
- SDK 的 `explanation.retrieval` 可用于检查实际参与重排的模型、原始 logit 和重排前的混合分。最终排序会压缩原始分值的范围，再结合原始混合分与意图匹配分。未进入深度重排窗口的候选保留原顺序。
- 模型按 XLM-R 规范联合分词，含特殊标记共 512 token，超长时优先截短较长的一侧。每批最多 8 对，按批内最长序列动态补齐。动态量化的结果会受到同批候选、输入顺序和 CPU 实现影响。
- 面向长文档，建议先切分成短段落再导入。重排只看到截断后的正文。涉及精确编号、日期、否定或历史状态时，应核对原文及关键词结果。

## 来源与许可

采用 [cross-encoder/mmarco-mMiniLMv2-L12-H384-v1](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/tree/1427fd652930e4ba29e8149678df786c240d8825) 官方仓库的 [AVX2 量化 ONNX 导出](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/tree/1427fd652930e4ba29e8149678df786c240d8825/onnx) 和原始分词器。模型采用 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)，随包附有原始许可正文 `LICENSE.txt` 和来源记录 `SOURCES.txt`。公开训练数据集为 mMARCO，包含中文。实际效果取决于候选集和使用场景。

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `model_quint8_avx2.onnx` | 118,620,016 | `6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b` |
| `tokenizer.json` | 17,082,660 | `62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626` |
| `LICENSE.txt` | 11,358 | `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30` |
