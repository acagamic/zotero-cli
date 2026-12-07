from setuptools import setup, find_packages

setup(
    name="zotero-cli",
    version="0.3.0",
    description="Command-line interface for the Zotero API",
    author="Johannes Baiter",
    author_email="johannes.baiter@gmail.com",
    url="https://github.com/jbaiter/zotero-cli",
    packages=find_packages(),
    include_package_data=True,
    install_requires=[
        "Click >= 8.1, < 9",
        "pypandoc >= 1.13, < 2",
        "Pyzotero >= 1.5, < 2",
        "keyring >= 25, < 26",
        "requests >= 2.31, < 3"],
    entry_points="""
        [console_scripts]
        zotcli=zotero_cli.cli:cli
    """)
