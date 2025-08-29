import requests
from bs4 import BeautifulSoup
import json
import time
import logging
import hashlib
import os
import argparse
from datetime import datetime
from flask import Flask, jsonify, render_template
from flask_cors import CORS

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('scraper.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

class RedditScraper:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })
        self.data_file = 'reddit_communities.jsonl'
        self.existing_ids = self.load_existing_ids()
        logger.info("RedditScraper initialized")
    
    def load_existing_ids(self):
        """Load existing community IDs to avoid duplicates"""
        existing_ids = set()
        if os.path.exists(self.data_file):
            try:
                with open(self.data_file, 'r', encoding='utf-8') as f:
                    for line in f:
                        data = json.loads(line.strip())
                        existing_ids.add(data.get('id', ''))
                logger.info(f"Loaded {len(existing_ids)} existing community IDs")
            except Exception as e:
                logger.error(f"Error loading existing IDs: {e}")
        return existing_ids
    
    def generate_community_id(self, name):
        """Generate unique ID for community"""
        return hashlib.md5(name.lower().encode()).hexdigest()
    
    def save_to_jsonl(self, communities):
        """Save communities to JSONL file"""
        new_communities = 0
        try:
            with open(self.data_file, 'a', encoding='utf-8') as f:
                for community in communities:
                    community_id = self.generate_community_id(community['name'])
                    if community_id not in self.existing_ids:
                        community_data = {
                            'id': community_id,
                            'name': community['name'],
                            'members': community['members'],
                            'description': community['description'],
                            'scraped_at': datetime.now().isoformat(),
                            'page': community.get('page', 1)
                        }
                        f.write(json.dumps(community_data) + '\n')
                        self.existing_ids.add(community_id)
                        new_communities += 1
                        logger.info(f"Saved new community: r/{community['name']}")
            
            logger.info(f"Saved {new_communities} new communities to {self.data_file}")
            return new_communities
        except Exception as e:
            logger.error(f"Error saving to JSONL: {e}")
            return 0
    
    def scrape_communities(self, page=1):
        """Scrape subreddit communities from Reddit's best communities page"""
        url = f"https://www.reddit.com/best/communities/{page}"
        logger.info(f"Starting to scrape page {page}: {url}")
        
        try:
            response = self.session.get(url)
            response.raise_for_status()
            logger.info(f"Successfully fetched page {page}, status: {response.status_code}")
            
            soup = BeautifulSoup(response.content, 'html.parser')
            communities = []
            
            # Save HTML for debugging
            os.makedirs('debug_pages', exist_ok=True)
            with open(f'debug_pages/debug_page_{page}.html', 'w', encoding='utf-8') as f:
                f.write(soup.prettify())
            logger.info(f"Saved debug HTML to debug_pages/debug_page_{page}.html")
            
            # Look for community links with r/ pattern
            subreddit_links = soup.find_all('a', href=lambda x: x and '/r/' in x and x.startswith('/r/'))
            logger.info(f"Found {len(subreddit_links)} subreddit links")
            
            # Process subreddit links
            for i, link in enumerate(subreddit_links):
                try:
                    href = link.get('href', '')
                    if href.startswith('/r/'):
                        subreddit_name = href.split('/r/')[-1].split('/')[0]
                        if subreddit_name and len(subreddit_name) > 0:
                            logger.info(f"Processing subreddit {i+1}: r/{subreddit_name}")
                            
                            # Find the parent container for this link
                            parent = link.find_parent()
                            attempts = 0
                            while parent and parent.name != 'body' and attempts < 10:
                                community_data = self.extract_community_data_improved(parent, subreddit_name, page)
                                if community_data:
                                    # Check if we already have this community
                                    if not any(c['name'] == community_data['name'] for c in communities):
                                        communities.append(community_data)
                                        logger.info(f"Extracted data for r/{subreddit_name}: {community_data['members']} members")
                                    break
                                parent = parent.find_parent()
                                attempts += 1
                except Exception as e:
                    logger.error(f"Error processing link {i+1}: {e}")
                    continue
            
            # Try alternative approach if we didn't find enough
            if len(communities) < 5:
                logger.warning(f"Only found {len(communities)} communities, trying alternative extraction")
                
                # Look for text patterns that might indicate communities
                import re
                all_text = soup.get_text()
                
                # Find all r/subreddit patterns in text
                subreddit_pattern = re.compile(r'r/([a-zA-Z0-9_]+)')
                matches = subreddit_pattern.findall(all_text)
                logger.info(f"Found {len(set(matches))} unique subreddit names in text")
                
                # Try to extract member counts from the page
                member_patterns = [
                    r'(\d+(?:\.\d+)?[KMB]?)\s*members?',
                    r'(\d+(?:,\d+)*)\s*members?',
                    r'(\d+(?:\.\d+)?[KMB]?)\s*subscribers?'
                ]
                
                member_counts = []
                for pattern in member_patterns:
                    member_matches = re.findall(pattern, all_text, re.IGNORECASE)
                    member_counts.extend(member_matches)
                
                logger.info(f"Found {len(member_counts)} potential member counts: {member_counts[:10]}")
                
                # Create communities from found data
                unique_subreddits = list(set(matches))[:len(member_counts)]
                for i, subreddit in enumerate(unique_subreddits):
                    if i < len(member_counts) and not any(c['name'] == subreddit for c in communities):
                        community_data = {
                            'name': subreddit,
                            'members': member_counts[i] if i < len(member_counts) else 'N/A',
                            'description': f'Community found on page {page}',
                            'page': page
                        }
                        communities.append(community_data)
                        logger.info(f"Added fallback community: r/{subreddit}")
            
            logger.info(f"Total communities extracted from page {page}: {len(communities)}")
            
            # Save to JSONL
            if communities:
                saved_count = self.save_to_jsonl(communities)
                logger.info(f"Saved {saved_count} new communities to dataset")
            
            return communities[:20]  # Limit to 20 communities per page
            
        except requests.RequestException as e:
            logger.error(f"Error fetching page {page}: {e}")
            return []
    
    def extract_community_data_improved(self, element, subreddit_name, page):
        """Extract community data from a DOM element with known subreddit name"""
        import re
        
        community = {
            'name': subreddit_name,
            'members': 'N/A',
            'description': '',
            'page': page
        }
        
        logger.debug(f"Extracting data for r/{subreddit_name}")
        
        # Look for faceplate-number tags for member count
        faceplate_number = element.find('faceplate-number')
        if faceplate_number:
            # Try to get the number attribute first
            number_attr = faceplate_number.get('number')
            if number_attr:
                community['members'] = number_attr
                logger.debug(f"Found members from faceplate-number attribute: {community['members']}")
            else:
                # Fallback to the text content
                faceplate_text = faceplate_number.get_text(strip=True)
                if faceplate_text:
                    community['members'] = faceplate_text
                    logger.debug(f"Found members from faceplate-number text: {community['members']}")
        
        # If no faceplate-number found, try traditional patterns
        if community['members'] == 'N/A':
            element_text = element.get_text() if element else ''
            member_patterns = [
                r'(\d+(?:\.\d+)?[KMB])\s*members?',
                r'(\d+(?:,\d+)*)\s*members?',
                r'(\d+(?:\.\d+)?[KMB])\s*subscribers?'
            ]
            
            for i, pattern in enumerate(member_patterns):
                match = re.search(pattern, element_text, re.IGNORECASE)
                if match:
                    community['members'] = match.group(1)
                    logger.debug(f"Found members using fallback pattern {i+1}: {community['members']}")
                    break
        
        # Extract description - look for actual community description text
        desc_candidates = []
        
        # Look for text elements that could be descriptions
        all_text_elements = element.find_all(text=True)
        
        for text_elem in all_text_elements:
            text = text_elem.strip()
            if (text and 
                len(text) > 15 and len(text) < 500 and  # More lenient length requirements
                subreddit_name.lower() not in text.lower() and
                not re.search(r'\d+\s*(member|subscriber|user)', text, re.IGNORECASE) and
                not text.lower().startswith('r/') and
                not re.match(r'^\d+[KMB]?$', text) and
                not text.isdigit() and
                # Exclude common Reddit interface text (reduced exclusions)
                not any(phrase in text.lower() for phrase in [
                    'join', 'view community', 'online', 'created', 'members', 'subscribers',
                    'browse reddit\'s', 'from reddit\'s best communities',
                    'click to', 'tap to', 'press to', 'go to', 'visit',
                    'sort by', 'filter', 'search', 'menu', 'settings', 'options',
                    'log in', 'sign up', 'register', 'login', 'logout', 'account',
                    'show more', 'load more', 'expand', 'collapse'
                ]) and
                # Check if it's not just navigation or UI text
                not re.match(r'^(post|posts|comment|comments|share|upvote|downvote)$', text.lower()) and
                # Avoid very short generic phrases
                not re.match(r'^(yes|no|ok|okay|here|there|this|that|more|less|new|old)$', text.lower())):
                desc_candidates.append(text)
        
        # Choose the best description candidate
        if desc_candidates:
            # Sort by length and prefer descriptions that seem more descriptive
            desc_candidates.sort(key=lambda x: (
                # Prefer longer descriptions
                len(x),
                # Prefer descriptions with descriptive words
                sum(1 for word in ['place', 'discussion', 'share', 'discuss', 'talk', 'community',
                                  'forum', 'group', 'people', 'users', 'fans', 'lovers', 'enthusiasts',
                                  'dedicated', 'devoted', 'focused', 'about', 'for', 'related',
                                  'everything', 'all', 'anything', 'stories', 'news', 'information',
                                  'tips', 'advice', 'help', 'support', 'questions', 'answers',
                                  'welcome', 'home', 'best', 'find', 'discover', 'explore'] 
                   if word in x.lower())
            ), reverse=True)
            
            # Take the best candidate
            best_desc = desc_candidates[0]
            if len(best_desc) > 300:
                best_desc = best_desc[:300] + "..."
            
            community['description'] = best_desc
            logger.debug(f"Found description for r/{subreddit_name}: {community['description'][:50]}...")
        
        # If still no description, leave it empty
        if not community['description']:
            community['description'] = ''
            logger.debug(f"No description found for r/{subreddit_name}")
        
        return community if community['name'] else None
    
    def scrape_page_range(self, start_page=1, end_page=1, delay=2):
        """Scrape multiple pages from start_page to end_page with delay between requests"""
        logger.info(f"Starting batch scraping from page {start_page} to {end_page}")
        
        total_communities = 0
        total_new_communities = 0
        
        for page in range(start_page, end_page + 1):
            logger.info(f"Scraping page {page} of {end_page}")
            
            try:
                communities = self.scrape_communities(page)
                total_communities += len(communities)
                
                # Count new communities (those that were actually saved)
                if communities:
                    new_count = self.save_to_jsonl(communities)
                    total_new_communities += new_count
                
                # Add delay between requests to be respectful to Reddit's servers
                if page < end_page:
                    logger.info(f"Waiting {delay} seconds before next page...")
                    time.sleep(delay)
                    
            except Exception as e:
                logger.error(f"Error scraping page {page}: {e}")
                continue
        
        logger.info(f"Batch scraping completed!")
        logger.info(f"Total communities found: {total_communities}")
        logger.info(f"New communities saved: {total_new_communities}")
        
        return {
            'total_pages': end_page - start_page + 1,
            'total_communities': total_communities,
            'new_communities': total_new_communities
        }

def main():
    """Main function to handle command line arguments"""
    parser = argparse.ArgumentParser(description='Reddit Communities Scraper')
    parser.add_argument('--start-page', type=int, default=1, 
                       help='Starting page number (default: 1)')
    parser.add_argument('--end-page', type=int, default=1,
                       help='Ending page number (default: 1)')
    parser.add_argument('--delay', type=int, default=2,
                       help='Delay between requests in seconds (default: 2)')
    parser.add_argument('--server', action='store_true',
                       help='Run as Flask web server instead of scraping')
    parser.add_argument('--output', type=str, default='reddit_communities.jsonl',
                       help='Output file name (default: reddit_communities.jsonl)')
    
    args = parser.parse_args()
    
    if args.server:
        # Run Flask server
        logger.info("Starting Flask web server...")
        app.run(debug=True, port=5000)
    else:
        # Run scraping
        scraper = RedditScraper()
        scraper.data_file = args.output
        
        if args.start_page > args.end_page:
            logger.error("Start page cannot be greater than end page")
            return
        
        if args.start_page == args.end_page:
            logger.info(f"Scraping single page: {args.start_page}")
            communities = scraper.scrape_communities(args.start_page)
            logger.info(f"Found {len(communities)} communities on page {args.start_page}")
        else:
            logger.info(f"Scraping pages {args.start_page} to {args.end_page}")
            result = scraper.scrape_page_range(args.start_page, args.end_page, args.delay)
            logger.info(f"Scraping completed: {result}")

# Flask routes
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/communities/<int:page>')
def get_communities(page):
    scraper = RedditScraper()
    communities = scraper.scrape_communities(page)
    return jsonify({
        'page': page,
        'communities': communities,
        'total': len(communities)
    })

if __name__ == '__main__':
    main()
