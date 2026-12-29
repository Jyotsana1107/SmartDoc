# SmartDoc

Local-first document automation built with Django.

## Initial setup

Create and activate a Python virtual environment, then install the packages in `requirements.txt`. Set `DJANGO_SECRET_KEY` in the environment before running Django commands. For local development, set `DJANGO_DEBUG=true`.

Apply the database migrations and run the development server on localhost:

```powershell
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

Open <http://127.0.0.1:8000/> to use SmartDoc:

1. Upload a `.docx` template and inspect its placeholders.
2. Configure field labels, input types, required status, defaults, ordering,
   and optional blank-line lengths.
3. Save the template, open it from the dashboard, fill its fields, and generate
   and download a completed Word document.

Original and staged templates are stored privately, outside `MEDIA_ROOT`.
`PRIVATE_MEDIA_ROOT` defaults to `private_media/` in the project directory and
can be changed with the `SMARTDOC_PRIVATE_MEDIA_ROOT` environment variable.
Keep this directory private; SmartDoc does not expose it through public media
URLs.

## DOCX compatibility experiments

The original inspection and rendering experiments remain available for
compatibility checks. Inspect the affidavit or synthetic fixture with:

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
