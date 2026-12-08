# -*- coding: utf-8 -*-
"""
解锁被登录限流锁定的账号。

用法（在 server 目录下执行）：
    python unlock_login.py

清空所有登录失败记录，立即恢复登录。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import server  # noqa: E402


def main():
    server.init_db()
    server.clear_failures()
    print('已清空所有账号的登录失败记录，现在可以重新登录了。')
    print('提示：如果总被锁，说明有人在外面试你的密码，考虑换一个更长的密码。')


if __name__ == '__main__':
    main()
