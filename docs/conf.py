from importlib.metadata import version as _version

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.coverage",
    "sphinx.ext.viewcode",
    "sphinx.ext.intersphinx",
]

autodoc_member_order = "bysource"
intersphinx_mapping = {"python": ("https://docs.python.org/3", None)}
source_suffix = ".rst"
root_doc = "index"
project = "pyvcd"
copyright = "2021, Western Digital Corporation"
author = "Peter Grayson and Steven Sprouse"
release = _version("pyvcd")
version = ".".join(release.split(".")[:2])
language = "en"
exclude_patterns = ["_build"]
pygments_style = "sphinx"

# Options for HTML output
html_theme = "sphinx_rtd_theme"
htmlhelp_basename = "pyvcddoc"

# Options for LaTeX output

latex_elements = {}
latex_documents = [
    (
        root_doc,
        "pyvcd.tex",
        "pyvcd Documentation",
        "Peter Grayson and Steven Sprouse",
        "manual",
    ),
]

# Options for manual page output
man_pages = [(root_doc, "pyvcd", "pyvcd Documentation", [author], 1)]

# Options for Texinfo output
texinfo_documents = [
    (
        root_doc,
        "pyvcd",
        "pyvcd Documentation",
        author,
        "pyvcd",
        "Value change dump (VCD) file support for Python",
        "Miscellaneous",
    ),
]
