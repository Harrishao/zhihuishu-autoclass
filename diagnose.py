# -*- coding: utf-8 -*-
import sys
import os

print("=" * 60)
print("Python 环境诊断")
print("=" * 60)
print(f"Python 解释器路径: {sys.executable}")
print(f"Python 版本: {sys.version}")
print(f"当前工作目录: {os.getcwd()}")
print("\nsys.path:")
for p in sys.path:
    print(f"  {p}")

print("\n" + "=" * 60)
print("检查 openai 库...")
print("=" * 60)
try:
    import openai
    print(f"✅ openai 库已成功导入！")
    print(f"   版本: {openai.__version__}")
    print(f"   位置: {openai.__file__}")
except ImportError as e:
    print(f"❌ 无法导入 openai: {e}")
    print("\n建议重新安装:")
    print("  pip install -r requirements.txt")
    print("  或者直接: pip install openai")

print("\n" + "=" * 60)
print("检查 requirements.txt 中的其他依赖...")
print("=" * 60)
try:
    import playwright
    print(f"✅ playwright 库已成功导入！")
except ImportError as e:
    print(f"❌ 无法导入 playwright: {e}")

print("\n诊断完成。")