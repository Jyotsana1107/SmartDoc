# SmartDoc

Local-first document automation built with Django.

## Initial setup

Create and activate a Python virtual environment, then install the packages in `requirements.txt`. Set `DJANGO_SECRET_KEY` in the environment before running Django commands. For local development, set `DJANGO_DEBUG=true`.

Run the development server on localhost with:

```powershell
python manage.py runserver 127.0.0.1:8000
```

DOCX compatibility experiments—covering placeholders in paragraphs, tables,
headers, and footers—are the first document-processing milestone, before
implementing the full application workflow.

## DOCX compatibility experiments

After installing the dependencies in `requirements.txt`, inspect the affidavit
or the synthetic fixture:

```powershell
python experiments\inspect_docx.py
python experiments\inspect_docx.py test_documents\compatibility_fixture.docx
```

Render both documents with synthetic values and verify the generated files:

```powershell
python experiments\generate_docx.py
```

Generated files go to `experiments\output\`. The compatibility fixture covers
paragraphs, a table, a header, a footer, a repeated placeholder, and a
placeholder split across Word runs. The generation script reports split-run
replacement separately from ordinary placeholder replacement.
