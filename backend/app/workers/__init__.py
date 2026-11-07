"""Celery Worker 包：任务实现与启动入口。

启动方式（在 backend 目录）：

    celery -A app.workers.tasks:celery_app worker -Q document.office,document.image,document.default,document.cleanup -c 2
    celery -A app.workers.tasks:celery_app beat
"""
