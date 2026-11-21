#!/bin/bash
# 实测 /archives 的 department_id 过滤是否生效（院系管理员视角）
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{"username":"院系管理员","password":"1234567890"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['data']['access_token'])")
q() { curl -s "http://127.0.0.1:8000/api/v1/archives?page=1&page_size=1$1" -H "Authorization: Bearer $TOKEN" | python3 -c "import sys,json;d=json.load(sys.stdin)['data'];print(d['total'])"; }
echo "无筛选:        $(q '')"
echo "dept=2 计算机:  $(q '&department_id=2')"
echo "dept=4 信息:    $(q '&department_id=4')"
echo "dept=7 学生:    $(q '&department_id=7')"
