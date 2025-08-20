import os
import json
import logging
from pathlib import Path
from datetime import datetime
from tqdm import tqdm
import sys

def setup_logging(session_id):
    """Setup logging for flattening process"""
    log_dir = Path(f"results/{session_id}/logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_dir / "flatten.log", encoding='utf-8'),
            logging.StreamHandler()
        ]
    )
    return logging.getLogger(__name__)

class YouTubeDataFlattener:
    def __init__(self, session_id):
        self.session_id = session_id
        self.logger = setup_logging(session_id)
        
        # Setup directories
        self.base_dir = Path(f"results/{session_id}")
        self.raw_dir = self.base_dir / "raw"
        self.flatten_dir = self.base_dir / "flatten"
        
        # Validate directories exist
        if not self.base_dir.exists():
            raise ValueError(f"Session directory not found: {self.base_dir}")
        
        if not self.raw_dir.exists():
            raise ValueError(f"Raw data directory not found: {self.raw_dir}")
        
        # Create flatten directory
        self.flatten_dir.mkdir(parents=True, exist_ok=True)
        
        # Statistics
        self.stats = {
            'files_processed': 0,
            'videos_flattened': 0,
            'errors': 0,
            'skipped_files': 0
        }
        
        self.logger.info(f"🔧 YouTube Data Flattener initialized")
        self.logger.info(f"📁 Session ID: {session_id}")
        self.logger.info(f"📂 Raw data: {self.raw_dir}")
        self.logger.info(f"📂 Output: {self.flatten_dir}")
        
        # Log available files for debugging
        raw_files = list(self.raw_dir.glob("*.json"))
        self.logger.info(f"📋 Found {len(raw_files)} raw JSON files to process")
        if raw_files:
            self.logger.info("📄 Sample files:")
            for i, file in enumerate(raw_files[:3]):  # Show first 3 files
                self.logger.info(f"  - {file.name}")
            if len(raw_files) > 3:
                self.logger.info(f"  ... and {len(raw_files) - 3} more files")
    
    def flatten_dict(self, d, parent_key='', sep='_'):
        """
        Recursively flatten nested dictionary structures
        """
        items = []
        
        if isinstance(d, dict):
            for k, v in d.items():
                new_key = f"{parent_key}{sep}{k}" if parent_key else k
                
                if isinstance(v, dict):
                    items.extend(self.flatten_dict(v, new_key, sep=sep).items())
                elif isinstance(v, list):
                    # Handle lists by indexing or converting to string
                    if len(v) == 0:
                        items.append((new_key, None))
                    elif all(isinstance(item, (str, int, float, bool, type(None))) for item in v):
                        # Simple list - join as string
                        items.append((new_key, ', '.join(str(item) for item in v if item is not None)))
                    else:
                        # Complex list - flatten each item with index
                        for i, item in enumerate(v):
                            if isinstance(item, dict):
                                items.extend(self.flatten_dict(item, f"{new_key}_{i}", sep=sep).items())
                            else:
                                items.append((f"{new_key}_{i}", item))
                else:
                    items.append((new_key, v))
        else:
            items.append((parent_key, d))
        
        return dict(items)
    
    def flatten_video_data(self, video_item, metadata):
        """
        Flatten a single video item from YouTube API response
        """
        try:
            # Start with metadata from scraping
            flattened = {
                'scraping_session_id': metadata.get('session_id'),
                'scraping_timestamp': metadata.get('scraped_at'),
                'scraping_api_key_index': metadata.get('api_key_index'),
                'search_region_code': metadata.get('region_code'),
                'search_keyword': metadata.get('keyword'),
                'search_page_number': metadata.get('page_number')
            }
            
            # Add video kind and ID at top level
            if 'kind' in video_item:
                flattened['item_kind'] = video_item['kind']
            
            if 'id' in video_item:
                if isinstance(video_item['id'], dict):
                    flattened.update(self.flatten_dict(video_item['id'], 'video_id'))
                else:
                    flattened['video_id'] = video_item['id']
            
            # Flatten snippet data
            if 'snippet' in video_item:
                snippet_flat = self.flatten_dict(video_item['snippet'], 'snippet')
                flattened.update(snippet_flat)
            
            # Flatten statistics (if present)
            if 'statistics' in video_item:
                stats_flat = self.flatten_dict(video_item['statistics'], 'statistics')
                flattened.update(stats_flat)
            
            # Flatten contentDetails (if present)
            if 'contentDetails' in video_item:
                content_flat = self.flatten_dict(video_item['contentDetails'], 'content_details')
                flattened.update(content_flat)
            
            # Add commonly used fields at top level for easy access
            self.add_convenience_fields(flattened)
            
            return flattened
            
        except Exception as e:
            self.logger.error(f"❌ Error flattening video data: {e}")
            self.logger.error(f"❌ Video item keys: {list(video_item.keys()) if isinstance(video_item, dict) else 'Not a dict'}")
            return None
    
    def add_convenience_fields(self, flattened):
        """
        Add commonly used fields at top level for easier access
        """
        # Video basics
        if 'video_id_videoId' in flattened:
            flattened['video_id'] = flattened['video_id_videoId']
        elif 'video_id' not in flattened and any(k.startswith('video_id') for k in flattened.keys()):
            # Try to find any video_id field
            for key, value in flattened.items():
                if key.startswith('video_id') and value:
                    flattened['video_id'] = value
                    break
        
        # Title and description
        if 'snippet_title' in flattened:
            flattened['title'] = flattened['snippet_title']
        
        if 'snippet_description' in flattened:
            flattened['description'] = flattened['snippet_description']
        
        # Channel info
        if 'snippet_channelTitle' in flattened:
            flattened['channel_title'] = flattened['snippet_channelTitle']
        
        if 'snippet_channelId' in flattened:
            flattened['channel_id'] = flattened['snippet_channelId']
        
        # Published date
        if 'snippet_publishedAt' in flattened:
            flattened['published_at'] = flattened['snippet_publishedAt']
        
        # Thumbnail URLs
        if 'snippet_thumbnails_high_url' in flattened:
            flattened['thumbnail_high_url'] = flattened['snippet_thumbnails_high_url']
        
        if 'snippet_thumbnails_medium_url' in flattened:
            flattened['thumbnail_medium_url'] = flattened['snippet_thumbnails_medium_url']
        
        if 'snippet_thumbnails_default_url' in flattened:
            flattened['thumbnail_default_url'] = flattened['snippet_thumbnails_default_url']
        
        # Statistics (convert to integers where possible)
        stat_fields = ['viewCount', 'likeCount', 'dislikeCount', 'commentCount', 'favoriteCount']
        for field in stat_fields:
            key = f'statistics_{field}'
            if key in flattened and flattened[key] is not None:
                try:
                    flattened[f'{field.lower()}'] = int(flattened[key])
                except (ValueError, TypeError):
                    flattened[f'{field.lower()}'] = 0
            else:
                # Set default values if statistics not available
                flattened[f'{field.lower()}'] = 0
        
        # Duration
        if 'content_details_duration' in flattened:
            flattened['duration'] = flattened['content_details_duration']
        
        # Category
        if 'snippet_categoryId' in flattened:
            flattened['category_id'] = flattened['snippet_categoryId']
        
        # Language
        if 'snippet_defaultAudioLanguage' in flattened:
            flattened['audio_language'] = flattened['snippet_defaultAudioLanguage']
        
        # Add YouTube URL
        if 'video_id' in flattened and flattened['video_id']:
            flattened['youtube_url'] = f"https://www.youtube.com/watch?v={flattened['video_id']}"
    
    def process_raw_file(self, file_path):
        """
        Process a single raw JSON file and extract flattened video data
        """
        try:
            self.logger.info(f"🔄 Processing file: {file_path.name}")
            
            with open(file_path, 'r', encoding='utf-8') as f:
                raw_data = json.load(f)
            
            # Extract metadata and API response
            metadata = raw_data.get('scraping_metadata', {})
            api_response = raw_data.get('api_response', {})
            
            # Log file structure for debugging
            self.logger.info(f"📋 File structure - Metadata keys: {list(metadata.keys())}")
            self.logger.info(f"📋 API response keys: {list(api_response.keys())}")
            
            items = api_response.get('items', [])
            self.logger.info(f"📊 Found {len(items)} video items in {file_path.name}")
            
            flattened_videos = []
            
            # Process each video item
            for i, video_item in enumerate(items):
                try:
                    flattened_video = self.flatten_video_data(video_item, metadata)
                    if flattened_video:
                        flattened_videos.append(flattened_video)
                    else:
                        self.logger.warning(f"⚠️ Failed to flatten video {i+1} in {file_path.name}")
                except Exception as e:
                    self.logger.error(f"❌ Error processing video {i+1} in {file_path.name}: {e}")
            
            self.stats['files_processed'] += 1
            self.stats['videos_flattened'] += len(flattened_videos)
            
            self.logger.info(f"✅ Processed {file_path.name}: {len(flattened_videos)} videos flattened")
            return flattened_videos
            
        except json.JSONDecodeError as e:
            self.logger.error(f"❌ Invalid JSON in file {file_path}: {e}")
            self.stats['errors'] += 1
            return []
        except Exception as e:
            self.logger.error(f"❌ Error processing file {file_path}: {e}")
            self.stats['errors'] += 1
            return []
    
    def run_flattening(self):
        """
        Main flattening process
        """
        start_time = datetime.now()
        
        self.logger.info("🔧 Starting data flattening process")
        
        # Find all raw JSON files
        raw_files = list(self.raw_dir.glob("*.json"))
        
        if not raw_files:
            self.logger.error("❌ No raw JSON files found to process")
            self.logger.error(f"❌ Checked directory: {self.raw_dir}")
            self.logger.error(f"❌ Directory exists: {self.raw_dir.exists()}")
            if self.raw_dir.exists():
                all_files = list(self.raw_dir.iterdir())
                self.logger.error(f"❌ Files in directory: {[f.name for f in all_files]}")
            return False
        
        self.logger.info(f"📁 Found {len(raw_files)} raw files to process")
        
        all_flattened_videos = []
        
        # Process files with progress bar
        with tqdm(raw_files, desc="Flattening files", unit="file") as pbar:
            for file_path in pbar:
                pbar.set_postfix({'file': file_path.name[:30]})
                
                flattened_videos = self.process_raw_file(file_path)
                all_flattened_videos.extend(flattened_videos)
                
                pbar.set_postfix({
                    'videos': len(all_flattened_videos),
                    'current': file_path.name[:20]
                })
        
        if not all_flattened_videos:
            self.logger.error("❌ No videos were successfully flattened")
            self.logger.error(f"❌ Files processed: {self.stats['files_processed']}")
            self.logger.error(f"❌ Errors encountered: {self.stats['errors']}")
            return False
        
        # Save flattened data
        output_file = self.flatten_dir / "flattened_videos.json"
        
        flattened_data = {
            'flattening_metadata': {
                'session_id': self.session_id,
                'flattened_at': datetime.now().isoformat(),
                'total_videos': len(all_flattened_videos),
                'files_processed': self.stats['files_processed'],
                'processing_errors': self.stats['errors']
            },
            'videos': all_flattened_videos
        }
        
        try:
            with open(output_file, 'w', encoding='utf-8') as f:
                json.dump(flattened_data, f, indent=2, ensure_ascii=False)
            
            self.logger.info(f"💾 Saved flattened data to {output_file}")
            
        except Exception as e:
            self.logger.error(f"❌ Failed to save flattened data: {e}")
            return False
        
        # Create flattening summary
        self.create_flattening_summary(start_time, output_file)
        
        return True
    
    def create_flattening_summary(self, start_time, output_file):
        """Create summary of flattening process"""
        elapsed_time = (datetime.now() - start_time).total_seconds()
        
        # Analyze field distribution
        field_analysis = self.analyze_field_distribution()
        
        summary_data = {
            'flattening_summary': {
                'session_id': self.session_id,
                'started_at': start_time.isoformat(),
                'completed_at': datetime.now().isoformat(),
                'duration_seconds': round(elapsed_time, 2),
                'output_file': str(output_file)
            },
            'statistics': self.stats,
            'field_analysis': field_analysis
        }
        
        summary_file = self.flatten_dir / "flattening_summary.json"
        with open(summary_file, 'w', encoding='utf-8') as f:
            json.dump(summary_data, f, indent=2, ensure_ascii=False)
        
        # Log final statistics
        self.logger.info("\n" + "="*60)
        self.logger.info("🔧 DATA FLATTENING COMPLETED")
        self.logger.info("="*60)
        self.logger.info(f"⏱️  Processing time: {elapsed_time:.1f} seconds")
        self.logger.info(f"📁 Files processed: {self.stats['files_processed']}")
        self.logger.info(f"🎬 Videos flattened: {self.stats['videos_flattened']}")
        self.logger.info(f"❌ Errors: {self.stats['errors']}")
        self.logger.info(f"📊 Unique fields found: {len(field_analysis.get('all_fields', []))}")
        self.logger.info(f"📁 Output file: {output_file}")
        self.logger.info(f"📊 Summary: {summary_file}")
        self.logger.info("="*60)
    
    def analyze_field_distribution(self):
        """Analyze what fields are available across all videos"""
        try:
            output_file = self.flatten_dir / "flattened_videos.json"
            if not output_file.exists():
                return {}
            
            with open(output_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            videos = data.get('videos', [])
            if not videos:
                return {}
            
            # Count field occurrences
            field_counts = {}
            all_fields = set()
            
            for video in videos:
                for field in video.keys():
                    all_fields.add(field)
                    field_counts[field] = field_counts.get(field, 0) + 1
            
            # Calculate coverage percentages
            total_videos = len(videos)
            field_coverage = {
                field: {
                    'count': count,
                    'percentage': round((count / total_videos) * 100, 1)
                }
                for field, count in field_counts.items()
            }
            
            # Identify core fields (present in 90%+ videos)
            core_fields = [field for field, stats in field_coverage.items() 
                          if stats['percentage'] >= 90]
            
            # Identify sparse fields (present in <50% videos)
            sparse_fields = [field for field, stats in field_coverage.items() 
                           if stats['percentage'] < 50]
            
            return {
                'total_videos': total_videos,
                'total_unique_fields': len(all_fields),
                'all_fields': sorted(list(all_fields)),
                'field_coverage': field_coverage,
                'core_fields': sorted(core_fields),
                'sparse_fields': sorted(sparse_fields)
            }
            
        except Exception as e:
            self.logger.error(f"❌ Error analyzing field distribution: {e}")
            return {}

def main():
    """Main execution function"""
    # Get session ID from command line or prompt user
    if len(sys.argv) > 1:
        session_id = sys.argv[1]
    else:
        print("📋 Available sessions:")
        results_dir = Path("results")
        if results_dir.exists():
            sessions = [d.name for d in results_dir.iterdir() if d.is_dir()]
            if sessions:
                sessions.sort(reverse=True)  # Show newest first
                for i, session in enumerate(sessions, 1):
                    print(f"  {i}. {session}")
                
                choice = input("\n🔢 Enter session number or session ID: ").strip()
                
                try:
                    if choice.isdigit():
                        session_id = sessions[int(choice) - 1]
                    else:
                        session_id = choice
                except (IndexError, ValueError):
                    print("❌ Invalid choice")
                    exit(1)
            else:
                print("❌ No sessions found in results directory")
                exit(1)
        else:
            session_id = input("📝 Enter session ID: ").strip()
    
    if not session_id:
        print("❌ Session ID is required")
        exit(1)
    
    print(f"🔧 Using session ID: {session_id}")
    
    try:
        flattener = YouTubeDataFlattener(session_id)
        success = flattener.run_flattening()
        
        if success:
            print(f"\n✅ Data flattening completed successfully!")
            print(f"📁 Check results in: results/{session_id}/flatten/")
            print(f"🔧 Next step: Run 3_analyze.py with session_id: {session_id}")
        else:
            print("❌ Data flattening failed. Check logs for details.")
            exit(1)
            
    except KeyboardInterrupt:
        print("\n⚠️ Flattening interrupted by user")
        exit(1)
    except Exception as e:
        print(f"❌ Critical error: {e}")
        exit(1)

if __name__ == "__main__":
    main()