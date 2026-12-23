from setuptools import Extension, setup

setup(ext_modules=[Extension("mixpkg._speedups", sources=["src/speedups.c"])])
