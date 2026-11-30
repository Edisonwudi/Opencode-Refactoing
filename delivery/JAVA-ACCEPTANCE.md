# AutoRefactor Java 离线验收

交付包和 Git 源码都使用同一条命令。在包含 `accept.py` 的目录下执行：

```sh
python3 accept.py
```

验收机需要本地 Linux/amd64 Docker 引擎、Git 和 Python 3.8 或以上版本。Windows 可以在已连接 Docker 的 WSL 2 终端运行。宿主机需要有空间存放约 7.3 GB 的镜像归档、Docker 导入的镜像和临时构建数据。容器使用本地 Docker 引擎的只读源码挂载、独立写入层和离线依赖。测试无需模型密钥。

### 第一次运行

将整个交付目录复制到验收机，保持 `accept.py`、`source.bundle`、`release.json` 和镜像压缩包在同一目录。脚本先核对交付文件的 SHA-256，再从 Git bundle 检出清单指定的提交。如果本机缺少固定 ID 的镜像，脚本会自动导入同目录的压缩包。每次测试按镜像 ID 启动。主机上的同名标签若指向其他镜像且需要导入，脚本会报告冲突。

从 Git checkout 执行时，脚本取当前已提交的 HEAD 创建独立工作副本。可用 `--image-archive /path/to/image.tar.gz` 指定首次导入的归档。交付包中的源码可单独检出：

```sh
git clone -b acceptance/java-v1 source.bundle Opencode-Refactoing
```

### 验收内容

| 阶段 | 验收依据 |
|---|---|
| 工具自检 | 使用镜像原入口加载源码，检查锁文件和离线依赖，运行仓库的 `self-check`，并对交付源码中的一个冻结 Java 样本执行 dry-run。 |
| Stirling-PDF | 在冻结项目上执行两个签名相关测试类。签名类的 11 个测试和配套覆盖类的 2 个测试都必须实际运行并通过。 |
| Apache Kerby | 通过工具运行时解析的项目测试配置执行离线 Maven `clean test`。检查两个 PKINIT 测试类都运行并通过，核对项目测试计数和测试证书还原情况。 |

Stirling-PDF 的有效历史日期为上海时间 2026-06-25 12:00。镜像内的 Gradle 初始化脚本仅向测试工作进程注入时钟。交付源码在容器入口自动安装按项目筛选的加载脚本，对签名测试、通配符筛选和全项目测试生效。Kerby 在临时容器中使用项目已有的测试密钥签发当次证书。脚本核对测试后的证书文件摘要。两个项目的源码提交都与镜像内的项目清单核对。

### 结果与范围

命令退出码为 0 表示三个阶段均通过。每次运行在 `runs/acceptance/` 下创建独立目录，包括 `summary.json`、各阶段日志、两个项目的计数和 JUnit XML。可用 `--output /path/to/reports` 指定报告父目录。失败时先查看 `summary.json` 的 `error` 或失败阶段对应的日志。

本验收覆盖源码与镜像配套、工具离线自检和两项已知证书回归。225 个样本的模型重构效果属于单独的实验，需要模型服务和另行约定的判定标准。

本包使用单提交源码快照和单层镜像 `autorefactor-java:acceptance-v1`。源码快照供挂载、运行和验收使用；历史补丁及依赖这些补丁的原镜像重建流程属于内部工程。冻结项目沿用原始项目提交号。镜像完整摘要与源码提交号见交付目录中的 `release.json`。
