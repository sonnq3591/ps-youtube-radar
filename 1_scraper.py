import os
import json
import requests
import time
from datetime import datetime, timedelta
from dotenv import load_dotenv
from pathlib import Path
import logging
from tqdm import tqdm

# Load environment variables
load_dotenv()

# Setup logging
def setup_logging(session_id):
    log_dir = Path(f"results/{session_id}/logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_dir / "scraper.log", encoding='utf-8'),
            logging.StreamHandler()
        ]
    )
    return logging.getLogger(__name__)

class YouTubeRawScraper:
    def __init__(self, session_id=None):
        # Create session ID for this run
        self.session_id = session_id or datetime.now().strftime("%Y%m%d%H%M%S")
        self.logger = setup_logging(self.session_id)
        
        # Load and validate API keys
        api_keys_str = os.getenv('YOUTUBE_API_KEYS')
        if not api_keys_str:
            raise ValueError("YOUTUBE_API_KEYS not found in .env file")
        
        self.api_keys = [key.strip() for key in api_keys_str.split(',') if key.strip()]
        if not self.api_keys:
            raise ValueError("No valid API keys found in YOUTUBE_API_KEYS")
        
        self.current_key_index = 0
        self.api_key = self.api_keys[self.current_key_index]
        
        # Load configuration from .env
        self.max_pages = int(os.getenv('MAX_PAGES', '5'))
        self.results_per_page = int(os.getenv('RESULTS_PER_PAGE', '50'))
        self.last_days = int(os.getenv('LAST_DAYS', '7'))
        
        # Video filters
        self.video_duration = os.getenv('VIDEO_DURATION_FILTER', 'any')
        self.search_order = os.getenv('SEARCH_ORDER', 'relevance')
        self.video_caption = os.getenv('VIDEO_CAPTION_FILTER', 'any')
        self.video_license = os.getenv('VIDEO_LICENSE_FILTER', 'any')
        
        # Parse regions with 'ALL' support
        vi_regions_str = os.getenv('VIETNAMESE_REGIONS', 'VN')
        en_regions_str = os.getenv('ENGLISH_REGIONS', 'ALL')
        
        # Handle Vietnamese regions (always specific)
        vi_regions = [region.strip() for region in vi_regions_str.split(',')]
        
        # Handle English regions (support 'ALL' or specific regions)
        if en_regions_str.strip().upper() == 'ALL':
            en_regions = ['ALL']  # Special marker for no region restriction
        else:
            en_regions = [region.strip() for region in en_regions_str.split(',')]
        
        self.regions = {
            'vi': vi_regions,
            'en': en_regions
        }
        
        self.base_url = "https://www.googleapis.com/youtube/v3"
        self.session = requests.Session()
        
        # Create output directories
        self.output_dir = Path(f"results/{self.session_id}")
        self.raw_dir = self.output_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        
        # Track statistics
        self.stats = {
            'total_requests': 0,
            'successful_requests': 0,
            'failed_requests': 0,
            'api_key_rotations': 0,
            'total_videos_found': 0,
            'files_created': 0
        }
        
        self.logger.info(f"🚀 YouTube Raw Scraper initialized")
        self.logger.info(f"📁 Session ID: {self.session_id}")
        self.logger.info(f"🔑 Available API keys: {len(self.api_keys)}")
        self.logger.info(f"📅 Searching videos from last {self.last_days} days")
        self.logger.info(f"📄 Max pages per query: {self.max_pages}")
        
        # Enhanced logging for region configuration
        vi_regions_display = ', '.join(self.regions['vi'])
        en_regions_display = 'ALL (Global)' if self.regions['en'] == ['ALL'] else ', '.join(self.regions['en'])
        
        self.logger.info(f"🌍 Vietnamese regions: {vi_regions_display}")
        self.logger.info(f"🌍 English regions: {en_regions_display}")
    
    def rotate_api_key(self):
        """Switch to the next API key in the list"""
        if len(self.api_keys) <= 1:
            self.logger.warning("⚠️ Only one API key available, cannot rotate")
            return False
        
        old_index = self.current_key_index
        self.current_key_index = (self.current_key_index + 1) % len(self.api_keys)
        self.api_key = self.api_keys[self.current_key_index]
        self.stats['api_key_rotations'] += 1
        
        self.logger.info(f"🔄 Rotated from API Key #{old_index + 1} to Key #{self.current_key_index + 1}")
        return True
    
    def make_api_request(self, url, params, max_retries=None):
        """Make API request with automatic key rotation on quota exceeded"""
        if max_retries is None:
            max_retries = len(self.api_keys)
        
        attempts = 0
        self.stats['total_requests'] += 1
        
        while attempts < max_retries:
            current_params = params.copy()
            current_params['key'] = self.api_key
            
            try:
                response = self.session.get(url, params=current_params, timeout=30)
                
                # Check for quota exceeded (403)
                if response.status_code == 403:
                    error_data = response.json().get('error', {})
                    error_reason = error_data.get('errors', [{}])[0].get('reason', '')
                    
                    if error_reason in ['quotaExceeded', 'dailyLimitExceeded']:
                        self.logger.warning(f"⚠️ API Key #{self.current_key_index + 1} quota exceeded")
                        
                        if self.rotate_api_key():
                            attempts += 1
                            time.sleep(1)
                            continue
                        else:
                            self.logger.error("❌ All API keys exhausted")
                            raise Exception("All API keys have exceeded their quota")
                
                response.raise_for_status()
                self.stats['successful_requests'] += 1
                return response
                
            except requests.exceptions.RequestException as e:
                self.logger.error(f"❌ API request failed with Key #{self.current_key_index + 1}: {e}")
                attempts += 1
                self.stats['failed_requests'] += 1
                
                if attempts < max_retries:
                    self.rotate_api_key()
                    time.sleep(2)
                else:
                    raise e
        
        raise Exception(f"Failed to make API request after {max_retries} attempts")
    
    def load_keywords(self, file_path):
        """Load keywords from JSON file"""
        try:
            if not Path(file_path).exists():
                self.logger.error(f"❌ Keywords file not found: {file_path}")
                return []
            
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                keywords = data.get('queries', [])
                self.logger.info(f"📋 Loaded {len(keywords)} keywords from {file_path}")
                return keywords
                
        except json.JSONDecodeError as e:
            self.logger.error(f"❌ Invalid JSON in keywords file {file_path}: {e}")
            return []
        except Exception as e:
            self.logger.error(f"❌ Error loading keywords from {file_path}: {e}")
            return []
    
    def save_raw_page(self, data, region, keyword, page_num, metadata):
        """Save raw API response to JSON file"""
        try:
            # Create safe filename
            safe_keyword = "".join(c for c in keyword if c.isalnum() or c in (' ', '-', '_')).strip()[:30]
            safe_keyword = safe_keyword.replace(' ', '_')
            
            filename = f"{region}_{safe_keyword}_Page{page_num:02d}.json"
            filepath = self.raw_dir / filename
            
            # Prepare data with metadata
            raw_data = {
                'scraping_metadata': {
                    'session_id': self.session_id,
                    'scraped_at': datetime.now().isoformat(),
                    'api_key_index': self.current_key_index + 1,
                    'search_params': metadata['search_params'],
                    'region_code': region,
                    'keyword': keyword,
                    'page_number': page_num,
                    'total_results': metadata.get('total_results', 0),
                    'results_per_page': metadata.get('results_per_page', 0),
                    'next_page_token': metadata.get('next_page_token'),
                    'prev_page_token': metadata.get('prev_page_token')
                },
                'api_response': data  # Complete raw API response
            }
            
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(raw_data, f, indent=2, ensure_ascii=False)
            
            self.stats['files_created'] += 1
            videos_count = len(data.get('items', []))
            self.stats['total_videos_found'] += videos_count
            
            self.logger.info(f"💾 Saved {videos_count} videos to {filename}")
            return filepath
            
        except Exception as e:
            self.logger.error(f"❌ Failed to save raw data: {e}")
            return None
    
    def search_videos_raw(self, keyword, language, region_code):
        """Search for videos and save raw API responses page by page"""
        region_display = 'Global' if region_code == 'ALL' else region_code
        self.logger.info(f"🔍 Searching '{keyword}' in {region_display} (lang: {language})")
        
        published_after = (datetime.now() - timedelta(days=self.last_days)).isoformat() + 'Z'
        next_page_token = None
        page_count = 0
        total_videos = 0
        saved_files = []
        
        # Progress bar for pages
        pbar = tqdm(total=self.max_pages, desc=f"{region_display}:{keyword[:20]}", 
                   unit="page", leave=False)
        
        try:
            while page_count < self.max_pages:
                # Build search parameters
                search_params = {
                    'part': 'snippet',
                    'q': keyword,
                    'type': 'video',
                    'order': self.search_order,
                    'publishedAfter': published_after,
                    'maxResults': min(self.results_per_page, 50),
                    'relevanceLanguage': language
                }
                
                # Add regionCode only if not 'ALL'
                if region_code != 'ALL':
                    search_params['regionCode'] = region_code
                
                # Add video filters
                if self.video_duration != 'any':
                    search_params['videoDuration'] = self.video_duration
                if self.video_caption != 'any':
                    search_params['videoCaption'] = self.video_caption
                if self.video_license != 'any':
                    search_params['videoLicense'] = self.video_license
                
                if next_page_token:
                    search_params['pageToken'] = next_page_token
                
                try:
                    # Make API request
                    response = self.make_api_request(f"{self.base_url}/search", search_params)
                    data = response.json()
                    
                    # Check if we have results
                    if 'items' not in data or not data['items']:
                        self.logger.info(f"🚫 No more results for '{keyword}' in {region_display} (page {page_count + 1})")
                        break
                    
                    videos_this_page = len(data['items'])
                    
                    # Smart pagination: Stop if we're getting diminishing returns
                    if videos_this_page < 10 and page_count > 0:  # Less than 10 videos on page 2+
                        self.logger.info(f"📉 Low results ({videos_this_page} videos) on page {page_count + 1}, stopping pagination for '{keyword}'")
                        # Still process this page but don't continue
                        should_continue = False
                    else:
                        should_continue = True
                    
                    # Extract video IDs and get detailed statistics
                    video_ids = [item['id']['videoId'] for item in data['items'] if item['id']['kind'] == 'youtube#video']
                    
                    if video_ids:
                        # Get detailed video information including statistics
                        detailed_videos = self.get_video_details(video_ids)
                        
                        # Replace items with detailed data
                        data['items'] = detailed_videos
                    
                    # Prepare metadata
                    metadata = {
                        'search_params': search_params,
                        'total_results': data.get('pageInfo', {}).get('totalResults', 0),
                        'results_per_page': data.get('pageInfo', {}).get('resultsPerPage', 0),
                        'next_page_token': data.get('nextPageToken'),
                        'prev_page_token': data.get('prevPageToken'),
                        'estimated_remaining_pages': max(0, (data.get('pageInfo', {}).get('totalResults', 0) - (page_count + 1) * self.results_per_page) // self.results_per_page)
                    }
                    
                    # Save raw page data (use 'GLOBAL' for filename when region is 'ALL')
                    file_region = 'GLOBAL' if region_code == 'ALL' else region_code
                    saved_file = self.save_raw_page(data, file_region, keyword, page_count + 1, metadata)
                    if saved_file:
                        saved_files.append(saved_file)
                    
                    total_videos += videos_this_page
                    
                    # Update progress
                    pbar.update(1)
                    pbar.set_postfix({'videos': total_videos})
                    
                    # Smart stopping conditions
                    next_page_token = data.get('nextPageToken')
                    total_results = data.get('pageInfo', {}).get('totalResults', 0)
                    
                    # Stop if no next page token
                    if not next_page_token:
                        self.logger.info(f"✅ No more pages available for '{keyword}' in {region_display}")
                        break
                    
                    # Stop if we've reached the estimated total
                    estimated_pages = (total_results + self.results_per_page - 1) // self.results_per_page
                    if page_count + 1 >= estimated_pages:
                        self.logger.info(f"✅ Reached estimated end ({estimated_pages} pages) for '{keyword}' in {region_display}")
                        break
                    
                    # Stop if low yield detected
                    if not should_continue:
                        break
                    
                    page_count += 1
                    
                    # Rate limiting
                    time.sleep(0.2)
                    
                except Exception as e:
                    self.logger.error(f"❌ Failed to process page {page_count + 1} for '{keyword}' in {region_display}: {e}")
                    break
            
        finally:
            pbar.close()
        
        self.logger.info(f"✅ Completed '{keyword}' in {region_display}: {total_videos} videos across {page_count} pages")
        return saved_files, total_videos
    
    def get_video_details(self, video_ids):
        """Get detailed video information including statistics - optimized batching"""
        if not video_ids:
            return []
        
        self.logger.info(f"📊 Fetching details for {len(video_ids)} videos in {(len(video_ids) + 49) // 50} batch(es)")
        
        detailed_videos = []
        
        # Process in batches of 50 (API limit)
        for i in range(0, len(video_ids), 50):
            batch_ids = video_ids[i:i+50]
            batch_num = (i // 50) + 1
            total_batches = (len(video_ids) + 49) // 50
            
            params = {
                'part': 'snippet,statistics,contentDetails',
                'id': ','.join(batch_ids),
                # Optional: Add fields parameter to reduce response size
                'fields': 'items(id,snippet(title,description,channelTitle,channelId,publishedAt,thumbnails,categoryId,defaultAudioLanguage),statistics(viewCount,likeCount,dislikeCount,commentCount,favoriteCount),contentDetails(duration,caption))'
            }
            
            try:
                self.logger.info(f"🔄 Processing batch {batch_num}/{total_batches} ({len(batch_ids)} videos)")
                
                response = self.make_api_request(f"{self.base_url}/videos", params)
                details_data = response.json()
                
                if 'items' in details_data:
                    batch_videos = details_data['items']
                    detailed_videos.extend(batch_videos)
                    
                    self.logger.info(f"✅ Batch {batch_num}: Retrieved {len(batch_videos)}/{len(batch_ids)} videos")
                    
                    # Check for missing videos
                    retrieved_ids = {video['id'] for video in batch_videos}
                    missing_ids = [vid for vid in batch_ids if vid not in retrieved_ids]
                    
                    if missing_ids:
                        self.logger.warning(f"⚠️ Batch {batch_num}: {len(missing_ids)} videos not found (deleted/private)")
                else:
                    self.logger.warning(f"⚠️ Batch {batch_num}: No items in API response")
                
                # Adaptive rate limiting based on batch size
                if len(batch_ids) >= 40:
                    time.sleep(0.2)  # Longer delay for large batches
                else:
                    time.sleep(0.1)  # Shorter delay for small batches
                
            except Exception as e:
                self.logger.error(f"❌ Error fetching batch {batch_num}: {e}")
                # Continue with other batches even if one fails
                continue
        
        self.logger.info(f"📊 Successfully retrieved {len(detailed_videos)}/{len(video_ids)} video details")
        return detailed_videos
    
    def create_session_summary(self):
        """Create a summary of the scraping session"""
        summary_data = {
            'session_info': {
                'session_id': self.session_id,
                'started_at': datetime.now().isoformat(),
                'configuration': {
                    'max_pages': self.max_pages,
                    'results_per_page': self.results_per_page,
                    'last_days': self.last_days,
                    'video_duration': self.video_duration,
                    'search_order': self.search_order,
                    'video_caption': self.video_caption,
                    'video_license': self.video_license
                }
            },
            'statistics': self.stats,
            'regions_processed': self.regions,
            'api_usage': {
                'total_keys_available': len(self.api_keys),
                'final_key_index': self.current_key_index + 1,
                'success_rate': round(self.stats['successful_requests'] / max(self.stats['total_requests'], 1) * 100, 2)
            }
        }
        
        summary_file = self.output_dir / "session_summary.json"
        with open(summary_file, 'w', encoding='utf-8') as f:
            json.dump(summary_data, f, indent=2, ensure_ascii=False)
        
        return summary_file
    
    def run_scraper(self):
        """Main scraper execution"""
        start_time = time.time()
        
        self.logger.info("🚀 Starting YouTube Raw Data Collection")
        self.logger.info(f"📁 Output directory: {self.output_dir}")
        
        # Load keywords
        vi_keywords = self.load_keywords('keywords_vi.json')
        en_keywords = self.load_keywords('keywords_en.json')
        
        if not vi_keywords and not en_keywords:
            self.logger.error("❌ No keywords loaded. Please check keyword files.")
            return False
        
        # Calculate total combinations
        vi_combinations = len(vi_keywords) * len(self.regions['vi'])
        en_combinations = len(en_keywords) * len(self.regions['en'])
        total_combinations = vi_combinations + en_combinations
        
        self.logger.info(f"📊 Total keyword-region combinations: {total_combinations}")
        self.logger.info(f"📊 Vietnamese: {vi_combinations} combinations ({len(vi_keywords)} keywords × {len(self.regions['vi'])} regions)")
        
        if self.regions['en'] == ['ALL']:
            self.logger.info(f"📊 English: {en_combinations} combinations ({len(en_keywords)} keywords × Global)")
        else:
            self.logger.info(f"📊 English: {en_combinations} combinations ({len(en_keywords)} keywords × {len(self.regions['en'])} regions)")
        
        # Main progress bar
        main_pbar = tqdm(total=total_combinations, desc="Overall Progress", unit="combo")
        
        try:
            processed = 0
            
            # Process Vietnamese keywords
            for keyword in vi_keywords:
                for region in self.regions['vi']:
                    try:
                        saved_files, video_count = self.search_videos_raw(keyword, 'vi', region)
                        processed += 1
                        main_pbar.update(1)
                        main_pbar.set_postfix({
                            'current': f"{region}:{keyword[:15]}...",
                            'files': self.stats['files_created'],
                            'videos': self.stats['total_videos_found']
                        })
                        time.sleep(1)  # Rate limiting between combinations
                    except Exception as e:
                        self.logger.error(f"❌ Failed processing VI keyword '{keyword}' in {region}: {e}")
                        processed += 1
                        main_pbar.update(1)
            
            # Process English keywords
            for keyword in en_keywords:
                for region in self.regions['en']:
                    try:
                        saved_files, video_count = self.search_videos_raw(keyword, 'en', region)
                        processed += 1
                        main_pbar.update(1)
                        
                        region_display = 'Global' if region == 'ALL' else region
                        main_pbar.set_postfix({
                            'current': f"{region_display}:{keyword[:15]}...",
                            'files': self.stats['files_created'],
                            'videos': self.stats['total_videos_found']
                        })
                        time.sleep(1)  # Rate limiting between combinations
                    except Exception as e:
                        region_display = 'Global' if region == 'ALL' else region
                        self.logger.error(f"❌ Failed processing EN keyword '{keyword}' in {region_display}: {e}")
                        processed += 1
                        main_pbar.update(1)
        
        finally:
            main_pbar.close()
        
        # Create session summary
        summary_file = self.create_session_summary()
        
        # Final statistics
        elapsed_time = time.time() - start_time
        self.logger.info("\n" + "="*60)
        self.logger.info("🎯 RAW DATA COLLECTION COMPLETED")
        self.logger.info("="*60)
        self.logger.info(f"⏱️  Total time: {elapsed_time:.1f} seconds")
        self.logger.info(f"📁 Files created: {self.stats['files_created']}")
        self.logger.info(f"🎬 Total videos found: {self.stats['total_videos_found']}")
        self.logger.info(f"🌐 API requests: {self.stats['successful_requests']}/{self.stats['total_requests']}")
        self.logger.info(f"🔄 Key rotations: {self.stats['api_key_rotations']}")
        self.logger.info(f"📊 Session summary: {summary_file}")
        self.logger.info(f"📁 Raw data location: {self.raw_dir}")
        self.logger.info("="*60)
        
        return True

def main():
    """Main execution function"""
    try:
        scraper = YouTubeRawScraper()
        success = scraper.run_scraper()
        
        if success:
            print(f"\n✅ Raw data collection completed successfully!")
            print(f"📁 Check results in: results/{scraper.session_id}/raw/")
            print(f"🔧 Next step: Run 2_flatten.py with session_id: {scraper.session_id}")
        else:
            print("❌ Raw data collection failed. Check logs for details.")
            exit(1)
            
    except KeyboardInterrupt:
        print("\n⚠️ Scraping interrupted by user")
        exit(1)
    except Exception as e:
        print(f"❌ Critical error: {e}")
        exit(1)

if __name__ == "__main__":
    main()