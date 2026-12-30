# 中文语义模型

v0.5 的中文检索使用独立的 512 维 BGE 模型。旧版 MiniLM 的向量为 384 维，两类向量分别计算相似度。启用中文模型不需要更改或删除旧版向量库。v0.5.1 默认复用[本地中文向量缓存](vector-cache.md)。

## 从源码准备模型

在仓库根目录使用安装了项目依赖的 Python 环境运行以下命令。第一条命令联网获取固定版本的权重、分词器和许可证，第二条命令只在本机检查完整性。

```sh
python tools/fetch_zh.py --output package/v0.5.3/zh-model
python tools/fetch_zh.py --output package/v0.5.3/zh-model --verify-only
```

将 `MEMPALACE_ZH_MODEL_DIR` 设为该目录的绝对路径。下面的 PowerShell 示例只影响当前终端和从它启动的进程。

```powershell
$env:MEMPALACE_ZH_MODEL_DIR = (Resolve-Path package/v0.5.3/zh-model).Path
```

Bash 用户可用下列命令。

```sh
export MEMPALACE_ZH_MODEL_DIR="$PWD/package/v0.5.3/zh-model"
```

设置环境变量后，重新启动使用该库的进程。如果使用共享服务，请先退出已有客户端，等旧服务退出后再启动。程序本身不会自动下载 BGE。未配置模型目录、文件缺失、摘要不符或显式启用 `MEMPALACE_EMBEDDING_BACKEND=hash` 时，中文编码器返回不可用。请勿把测试用哈希向量与既有语义库混用。

## 离线验证

下面的脚本只编码示例句子。它不会打开个人记忆库，也不会向外部服务提交内容。输出的每行是一个查询，对应各条示例记忆的余弦相似度。数值并非准确率或置信概率。

```python
from mempalace_evolve.core.zh_encoder import get_encoder

encoder = get_encoder()
if encoder is None:
    raise RuntimeError("请检查中文模型目录、文件完整性和嵌入后端设置。")

documents = encoder.encode(["相册中被移除的照片会在回收站保留三十天。", "列车时刻表每天更新。"])
questions = encoder.encode(["怎样找回误删的图片？"], query=True)
print(encoder.name, documents.shape, questions @ documents.T)
```

## 版本与推理约定

- 原模型为 [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5/tree/7999e1d3359715c523056ef9478215996d62a620)，采用 MIT 许可。权重使用 [Xenova 的 ONNX 量化版本](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)，分词器与上游原模型同一文件。权重和分词器保持原样，模型目录包含 [FlagEmbedding 许可证](https://github.com/FlagOpen/FlagEmbedding/blob/897baa67c0ffddbfccf4e6776ff55310d67809d4/LICENSE) 与 `SOURCES.txt`。
- 分词器按 512 个 token 截断，计入查询指令和特殊标记。正文直接编码，`query=True` 使用[模型卡](https://huggingface.co/BAAI/bge-small-zh-v1.5#usage)建议的中文检索指令。超过限制的正文只用开头计算该段向量，长文档宜先分段。
- ONNX Runtime 在 CPU 上推理。取末层第一个标记的向量并做 L2 归一化，返回形状为 `(条目数, 512)` 的 `float32` 数组。动态量化可能受同批其他文本影响，因此每条单独编码，避免索引重建与逐条更新时的批次差异。

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `model_quantized.onnx` | 24,010,842 | `15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc` |
| `tokenizer.json` | 439,125 | `48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26` |
| `LICENSE.txt` | 1,065 | `587a673933425dbc36ec61268d3b954051b2d3ef3c9b322ede357976055ffdd5` |
