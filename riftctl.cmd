@rem Needs Python 3.11 or newer; PYTHON says which one to take.
@if not defined PYTHON set PYTHON=python
@"%PYTHON%" "%~dp0riftctl.py" %*
