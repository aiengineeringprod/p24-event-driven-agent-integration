import { bookLink } from "./book-link-data";

export default function BookLink() {
  const downloadQr = () => {
    const blob = new Blob([bookLink.qrSvg], { type: "image/svg+xml" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${bookLink.project}-qr.svg`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  return (
    <article className="knowledge-page book-link">
      <header>
        <h2>From the Book</h2>
        <p>This project implements one chapter of <em>Engineering Agentic AI</em>. Read the chapter, then run the code.</p>
      </header>
      <section className="card">
        <h3>Chapter {bookLink.chapterNumber}: {bookLink.chapterTitle}</h3>
        <p>PRD: {bookLink.prd}</p>
        <p>EPUB location: <code>{bookLink.epubFile}</code></p>
      </section>
      <section className="card">
        <h3>Reading path</h3>
        <ol>
          {bookLink.readingPath.map((heading) => <li key={heading}>{heading}</li>)}
        </ol>
      </section>
      <section className="card book-qr">
        <h3>Project repository</h3>
        <div aria-label={`QR code for ${bookLink.project}`} dangerouslySetInnerHTML={{ __html: bookLink.qrSvg }} style={{ width: 180 }} />
        <p><a href={bookLink.repoUrl} target="_blank" rel="noreferrer">{bookLink.repoUrl}</a></p>
        <button type="button" onClick={downloadQr}>Download QR (SVG)</button>
      </section>
    </article>
  );
}
