"""S3-MATCH-034 会员空间平台 · 双方意愿确认记录与有效连接计数。

本包实现需求中的四块交付物：
1. 确认接口 POST /api/opps/{id}/confirm
2. 服务函数 confirm_by_member（供 S3-MINI 会员小程序调用）
3. effective_connection 模型与 Alembic 迁移
4. 计数接口 GET /api/match/connections/count
"""

__version__ = "1.0.0"
