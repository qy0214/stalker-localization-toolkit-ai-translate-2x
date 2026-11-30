# -*- coding: utf-8 -*-
"""语音工坊下载源清单；纯数据模块，宿主插件可安全导入。"""
from __future__ import annotations

PIP_SOURCES = (
    "https://pypi.org/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://mirrors.cloud.tencent.com/pypi/simple",
    "https://pypi.mirrors.ustc.edu.cn/simple",
    "https://repo.huaweicloud.com/repository/pypi/simple",
)
TORCH_CUDA_VERSIONS = {"cu128": "2.11.0", "cu126": "2.14.1", "cu130": "2.14.1"}
TORCH_CUDA_SOURCES = {
    cuda: (
        # 国内镜像优先（2026-11-30 实测：阿里云可用，官方源直连常超时）
        ("阿里云镜像", "https://mirrors.aliyun.com/pytorch-wheels/" + cuda),
        ("SJTU 镜像", "https://mirror.sjtu.edu.cn/pytorch-wheels/" + cuda),
        ("PyTorch 官方", "https://download.pytorch.org/whl/" + cuda),
    )
    for cuda in TORCH_CUDA_VERSIONS
}


def model_download_sources(repo, filename):
    encoded = "/".join(repo.split("/"))
    file_path = "/".join(filename.split("/"))
    return [
        ("ModelScope", "https://modelscope.cn/api/v1/models/%s/repo?Revision=master&FilePath=%s"
         % (encoded, file_path)),
        ("ModelScope-www", "https://www.modelscope.cn/api/v1/models/%s/repo?Revision=master&FilePath=%s"
         % (encoded, file_path)),
        ("ModelScope-CDN", "https://modelscope.cn/api/v1/models/%s/repo?Revision=master&FilePath=%s&download=true"
         % (encoded, file_path)),
        ("HF-Mirror", "https://hf-mirror.com/%s/resolve/main/%s"
         % (encoded, file_path)),
        ("HF-Mirror-net", "https://hf-mirror.net/%s/resolve/main/%s"
         % (encoded, file_path)),
        ("HuggingFace", "https://huggingface.co/%s/resolve/main/%s"
         % (encoded, file_path)),
        ("HuggingFace-co", "https://hf.co/%s/resolve/main/%s"
         % (encoded, file_path)),
    ]
