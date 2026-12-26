from gpt_researcher.scraper.pdf.pdf import PDFScraper


def scrape_pdf(url) -> str:
    """Scrape a pdf

    Args:
        url (str): The url of the pdf to scrape

    Returns:
        str: The text scraped from the pdf
    """
    content, _, _ = PDFScraper(url).scrape()
    return content
