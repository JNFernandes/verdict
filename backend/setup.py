from setuptools import setup

setup(
    name="verdict",
    version="0.1.0",
    py_modules=["cli"],        # ← tells setuptools cli.py is a top-level module
    install_requires=[
        "anthropic>=0.25.0",
        "python-dotenv>=1.0.0",
        "fastapi>=0.110.0",
        "uvicorn>=0.29.0",
        "sqlalchemy>=2.0.0",
        "aiofiles>=23.0.0",
        "click>=8.1.0",
        "rich>=13.0.0",
        "aiohttp>=3.9.0",
        "setuptools>=68.0.0",
    ],
    entry_points={
        "console_scripts": [
            "verdict=cli:cli",
        ],
    },
)