# -*- coding: utf-8 -*-
"""
忘记密码时的应急脚本。

用法（在 server 目录下执行）：
    python reset_password.py 新密码

不需要旧密码，也不需要启动服务。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import server  # noqa: E402


def main():
    if len(sys.argv) < 2:
        print('用法：python reset_password.py 新密码')
        print('例如：python reset_password.py mynewpass123')
        return

    new_password = sys.argv[1]
    if len(new_password) < 6:
        print('密码至少 6 位')
        return

    server.init_db()  # 顺便确保账号存在
    server.set_password(server.ADMIN_USERNAME, new_password)
    print('已重置账号 %s 的密码。' % server.ADMIN_USERNAME)
    print('请重启后端服务，然后用新密码登录。')


if __name__ == '__main__':
    main()
