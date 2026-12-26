from bs4 import BeautifulSoup
from urllib.parse import urljoin
import requests
from ..utils import get_relevant_images, extract_title

# Connect and read timeouts, in seconds. :-)
REQUEST_TIMEOUT = (5, 30)


class WebBaseLoaderScraper:

    def __init__(self, link, session=None):
        self.link = link
        self.session = session or requests.Session()

    def scrape(self) -> tuple:
        """
        This Python function scrapes content from a webpage using a WebBaseLoader object and returns the
        concatenated page content.
        
        Returns:
          The `scrape` method is returning a string variable named `content` which contains the
        concatenated page content from the documents loaded by the `WebBaseLoader`. If an exception
        occurs during the process, an error message is printed and an empty string is returned.
        """
        try:
            from langchain_community.document_loaders import WebBaseLoader
            loader = WebBaseLoader(self.link, session=self.session)
            loader.requests_kwargs = {"verify": False, "timeout": REQUEST_TIMEOUT}
            docs = loader.load() or []
            content = ""

            for doc in docs:
                if doc is None:
                    continue
                page = getattr(doc, "page_content", None)
                if page is None:
                    continue
                content += str(page)

            image_urls, title = [], ""
            try:
                response = self.session.get(self.link, timeout=REQUEST_TIMEOUT)
                soup = BeautifulSoup(response.content, 'html.parser')
                image_urls = get_relevant_images(soup, self.link)

                # Extract the title using the utility function
                title = extract_title(soup)
            except Exception as e:
                print("Error extracting images/title! : " + str(e))

            return content, image_urls, title

        except Exception as e:
            print("Error! : " + str(e))
            return "", [], ""
