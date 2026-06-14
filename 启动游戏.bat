@echo off
cd /d "%~dp0"
:: 清除 PyPy/CPython 的 pyc 缓存冲突
if exist __pycache__ rmdir /s /q __pycache__
:: 用 PyPy 运行（速度快5倍）
C:\PyPy\pypy3.exe main_pypy.py %*
