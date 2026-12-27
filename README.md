# SmartDoc

Local-first document automation built with Django.

## Initial setup

Create and activate a Python virtual environment, then install the packages in `requirements.txt`. Set `DJANGO_SECRET_KEY` in the environment before running Django commands. For local development, set `DJANGO_DEBUG=true`.

Run the development server on localhost with:

```powershell
python manage.py runserver 127.0.0.1:8000
```

The DOCX compatibility check—covering placeholders in paragraphs, tables,
headers, and footers—will be the first document-processing milestone, before
implementing the full application workflow.
