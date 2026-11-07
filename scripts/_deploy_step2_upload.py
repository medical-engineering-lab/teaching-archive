"""部署执行步骤 2：SFTP 上传部署包与权威 docx，解压覆盖到 /root/tams-prod。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

PKG = r"D:\work\tams-deploy.tar.gz"
DOCX = r"D:\work\jaioxuedangan\教学档案纵表格式(85).docx"

c = connect()
sftp = c.open_sftp()

print("上传部署包（4.5MB）...")
sftp.put(PKG, "/root/tams-deploy.tar.gz")
print("上传权威 docx...")
sftp.put(DOCX, "/root/tams-upload-docx")
sftp.close()
print("上传完成")

steps = [
    ("包体校验", "ls -lh /root/tams-deploy.tar.gz | awk '{print $5}'"),
    ("解压覆盖（保留 .env，包内无 .env）", "cd /root/tams-prod && tar -xzf /root/tams-deploy.tar.gz && echo EXTRACTED"),
    ("docx 就位 backend/", "cp /root/tams-upload-docx '/root/tams-prod/backend/教学档案纵表格式(85).docx' && ls -lh /root/tams-prod/backend/*.docx | awk '{print $5, $9}'"),
    ("迁移 0009 就位", "ls /root/tams-prod/backend/migrations/versions/ | tail -3"),
    ("dist 就位", "ls /root/tams-prod/frontend/dist/index.html && ls /root/tams-prod/frontend/dist/assets | wc -l"),
    (".env 仍在", "ls /root/tams-prod/.env && echo ENV_OK"),
    ("完整性门禁脚本就位", "ls /root/tams-prod/backend/scripts/check_form_completeness.py"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=120)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
