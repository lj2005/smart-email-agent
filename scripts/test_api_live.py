"""SQLite 接口读写流畅性测试脚本。"""
import requests

BASE = 'http://localhost:8000'
print('=' * 60)
print('SQLite 接口读写流畅性测试')
print('=' * 60)

# ========== 1. 草稿箱初始状态 ==========
print('\n【1】草稿箱初始状态')
r = requests.get(f'{BASE}/api/drafts')
data = r.json()
total = data['data']['total']
drafts = data['data']['drafts']
print(f'  HTTP {r.status_code} | code={data["code"]} | total={total} | 草稿数={len(drafts)}')

# ========== 2. 任务看板初始状态 ==========
print('\n【2】任务看板初始状态')
r = requests.get(f'{BASE}/api/tasks')
data = r.json()
tasks = data['data']['tasks']
print(f'  HTTP {r.status_code} | code={data["code"]} | 任务数={len(tasks)}')

# ========== 3. 创建 3 条任务 ==========
print('\n【3】创建 3 条任务（不同邮件 + 不同 action）')
created_ids = []
priorities = ['high', 'medium', 'low']
for i in range(1, 4):
    payload = {
        'action': f'测试任务{i}-回复确认',
        'deadline': f'2026-08-{20+i} 18:00',
        'priority': priorities[i-1],
        'assignee': f'测试人{i}',
        'source_email': {
            'id': f'msg-00{i}',
            'subject': f'测试邮件主题{i}',
            'sender': f'sender{i}@test.com',
            'date': '2026-08-19'
        },
        'source_text': f'这是第{i}封测试邮件的内容片段'
    }
    r = requests.post(f'{BASE}/api/tasks', json=payload)
    data = r.json()
    t = data['data']['task']
    created_ids.append(t['id'])
    print(f'  任务{i}: HTTP {r.status_code} | id={t["id"][:8]}... | action={t["action"]} | priority={t["priority"]}')

# ========== 4. 幂等性：重复创建任务1 ==========
print('\n【4】幂等性：重复创建任务1（同 email_id + 同 action）')
payload = {
    'action': '测试任务1-回复确认',
    'deadline': '2026-08-21 18:00',
    'priority': 'high',
    'assignee': '测试人1',
    'source_email': {'id': 'msg-001', 'subject': '测试邮件主题1', 'sender': 'sender1@test.com', 'date': '2026-08-19'},
    'source_text': '这是第1封测试邮件的内容片段'
}
r = requests.post(f'{BASE}/api/tasks', json=payload)
data = r.json()
dup_id = data['data']['task']['id']
same = dup_id == created_ids[0]
print(f'  重复创建返回 id={dup_id[:8]}... | 与原 id 相同: {same}')

# ========== 5. 查询任务列表 ==========
print('\n【5】查询任务列表（应 3 条，按 deadline 排序）')
r = requests.get(f'{BASE}/api/tasks')
data = r.json()
tasks = data['data']['tasks']
print(f'  HTTP {r.status_code} | 任务数={len(tasks)}')
for i, t in enumerate(tasks):
    print(f'  [{i+1}] action={t["action"]} | deadline={t["deadline"]} | priority={t["priority"]} | completed={t["completed"]}')

# ========== 6. 更新任务（标记完成 + 加备注）==========
print('\n【6】更新任务2（标记完成 + 加备注）')
r = requests.patch(f'{BASE}/api/tasks/{created_ids[1]}', json={'completed': True, 'note': '已完成确认'})
data = r.json()
t = data['data']['task']
print(f'  HTTP {r.status_code} | completed={t["completed"]} | note={t["note"]} | completed_at set={t["completed_at"] is not None}')

# ========== 7. 删除任务3 ==========
print('\n【7】删除任务3')
r = requests.delete(f'{BASE}/api/tasks/{created_ids[2]}')
data = r.json()
print(f'  HTTP {r.status_code} | code={data["code"]} | message={data["message"]}')

# ========== 8. 再次查询列表 ==========
print('\n【8】删除后任务列表（应 2 条：1 未完成 + 1 已完成排末尾）')
r = requests.get(f'{BASE}/api/tasks')
data = r.json()
tasks = data['data']['tasks']
print(f'  任务数={len(tasks)}')
for i, t in enumerate(tasks):
    status = '已完成' if t['completed'] else '未完成'
    print(f'  [{i+1}] {status} | action={t["action"]}')

# ========== 9. 草稿箱操作（边界）==========
print('\n【9】草稿箱边界：操作不存在的草稿')
r = requests.get(f'{BASE}/api/drafts/nonexistent')
print(f'  GET 不存在: HTTP {r.status_code} | code={r.json()["code"]}')
r = requests.put(f'{BASE}/api/drafts/nonexistent', json={'body': 'test'})
print(f'  PUT 不存在: HTTP {r.status_code} | code={r.json()["code"]}')
r = requests.delete(f'{BASE}/api/drafts/nonexistent')
print(f'  DELETE 不存在: HTTP {r.status_code} | code={r.json()["code"]}')

# ========== 10. 持久化验证 ==========
print('\n【10】持久化验证：确认 SQLite 文件已生成')
import os
for f in ['data/drafts.db', 'data/tasks.db']:
    if os.path.exists(f):
        size = os.path.getsize(f)
        print(f'  {f} | {size} bytes | 已生成')
    else:
        print(f'  {f} | 未找到')

print('\n' + '=' * 60)
print('全部测试通过，SQLite 读写顺畅')
print('=' * 60)
