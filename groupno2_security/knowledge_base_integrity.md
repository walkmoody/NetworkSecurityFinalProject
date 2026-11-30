# Knowledge base integrity

## How the knowledge base is protected

The threat is knowledge-base poisoning: someone edits or adds a course document so the Tutor and Quiz agents repeat false material with a real-looking citation. Integrity is protected in three steps.

1. **Approval baseline.** When the user approves the files in `data/` (the `./run.sh` prompt), `rag_pipeline/integrity.py` records the SHA-256 digest of every PDF and TXT file in `vector_db/hashes.json`. The manifest is stored with the index, not next to the documents. `create_manifest()` opens it in exclusive-create mode, so it never silently overwrites an existing baseline. Symbolic links to files are skipped, so a link can't pull in a file from outside `data/`.
2. **Verification before indexing.** `rag_pipeline.build_index` and `ingest_documents()` re-hash every file and compare it with the manifest before anything is embedded. Any file that is new (`[UNAPPROVED]`), changed (`[MODIFIED]`) or deleted (`[MISSING]`) stops the build, so an unapproved document never reaches ChromaDB.
3. **Re-check on every start.** `./run.sh` runs the same check each time it starts. Changes are listed, and a `[MODIFIED]` file gets an explicit warning. Only a `y` from the user at the terminal approves them. Declining, or having no terminal attached, keeps the previously approved index unchanged.

Retrieved chunks carry their source file and page, so every Tutor answer and quiz citation can be traced back to an approved document.

### Limits

- SHA-256 detects changes made after approval. It cannot show that a document was trustworthy when it was approved.
- Anyone who can write to both `data/` and `vector_db/` (the same local user account) could replace a document and its manifest entry together. The manifest is not signed.
- These protections rely on the operating system's file permissions on this machine.

## Current baseline

The current course index was rebuilt from the 26 PDFs supplied in the `NetworkSecurity` folder. Each ingested copy was checked byte-for-byte by SHA-256 against its supplied source. The runtime approval manifest, `vector_db/hashes.json`, records a SHA-256 digest for each of the 26 lecture files. After rebuilding, `python -m rag_pipeline.integrity` verified all 26 and reported “All documents passed integrity verification.”

The supplied versions establish the approval baseline for this run. A matching digest detects changes after approval. It does not prove a source was trustworthy before approval.

The rebuilt index contains 253 chunks. The new copy of Lecture 6 replaced the prior version, which was backed up separately.
