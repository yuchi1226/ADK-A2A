"""依 configs/*.yaml 產生 Modelfile 並建立各 Agent 專屬的 Ollama 模型。

提示詞由程式在執行時帶入（單一來源是 YAML），Modelfile 只固定基底模型與推論參數。
"""
import subprocess
import sys

from slm import ROOT, load_config

(ROOT / "modelfiles").mkdir(exist_ok=True)
for name in ("appointment", "tech", "billing"):
    m = load_config(name)["model"]
    path = ROOT / "modelfiles" / f"{name}.Modelfile"
    path.write_text(
        f"FROM {m['base']}\nPARAMETER num_ctx {m['num_ctx']}\n"
        f"PARAMETER temperature {m['params']['temperature']}\nPARAMETER top_p {m['params']['top_p']}\n",
        encoding="utf-8")
    if "--dry-run" not in sys.argv:
        subprocess.run(["ollama", "pull", m["base"]], check=True)
        subprocess.run(["ollama", "create", m["name"], "-f", str(path)], check=True)
    print(f"{m['name']} ← {m['base']}")
