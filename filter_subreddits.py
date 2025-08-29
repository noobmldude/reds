#!/usr/bin/env python3
"""
Reddit Communities Topic Filter

This script filters subreddits from JSONL files based on topic relevance
using a local Ollama LLM model.
"""

import json
import argparse
import logging
import yaml
import requests
import os
import sys
from pathlib import Path
from typing import List, Dict, Any, Optional
import time

class OllamaClient:
    """Client for interacting with Ollama API"""
    
    def __init__(self, url: str, model: str, timeout: int = 30):
        self.url = url.rstrip('/')
        self.model = model
        self.timeout = timeout
        self.session = requests.Session()
        
    def is_available(self) -> bool:
        """Check if Ollama server is available"""
        try:
            response = self.session.get(f"{self.url}/api/tags", timeout=5)
            return response.status_code == 200
        except requests.RequestException:
            return False
    
    def check_model_available(self) -> bool:
        """Check if the specified model is available"""
        try:
            response = self.session.get(f"{self.url}/api/tags", timeout=5)
            if response.status_code == 200:
                models = response.json().get('models', [])
                return any(model['name'].startswith(self.model) for model in models)
            return False
        except requests.RequestException:
            return False
    
    def generate_response(self, prompt: str) -> Optional[str]:
        """Generate response from Ollama model"""
        try:
            payload = {
                "model": self.model,
                "prompt": prompt,
                "stream": False
            }
            
            response = self.session.post(
                f"{self.url}/api/generate",
                json=payload,
                timeout=self.timeout
            )
            
            if response.status_code == 200:
                result = response.json()
                return result.get('response', '').strip()
            else:
                logging.error(f"Ollama API error: {response.status_code} - {response.text}")
                return None
                
        except requests.RequestException as e:
            logging.error(f"Error communicating with Ollama: {e}")
            return None

class SubredditFilter:
    """Main class for filtering subreddits by topic relevance"""
    
    def __init__(self, config_path: str = "config.yaml"):
        self.config = self.load_config(config_path)
        self.setup_logging()
        
        # Initialize Ollama client
        ollama_config = self.config['ollama']
        self.ollama = OllamaClient(
            url=ollama_config['url'],
            model=ollama_config['model'],
            timeout=ollama_config['timeout']
        )
        
        # Filter configuration
        filter_config = self.config['filter']
        self.confidence_threshold = filter_config['confidence_threshold']
        self.batch_size = filter_config['batch_size']
        self.output_suffix = filter_config['output_suffix']
        
        logging.info(f"SubredditFilter initialized with model: {ollama_config['model']}")
    
    def load_config(self, config_path: str) -> Dict[str, Any]:
        """Load configuration from YAML file"""
        try:
            with open(config_path, 'r') as f:
                return yaml.safe_load(f)
        except FileNotFoundError:
            logging.error(f"Configuration file {config_path} not found")
            sys.exit(1)
        except yaml.YAMLError as e:
            logging.error(f"Error parsing configuration file: {e}")
            sys.exit(1)
    
    def setup_logging(self):
        """Setup logging configuration"""
        log_config = self.config['logging']
        logging.basicConfig(
            level=getattr(logging, log_config['level']),
            format=log_config['format'],
            handlers=[
                logging.StreamHandler(),
                logging.FileHandler('filter_subreddits.log')
            ]
        )
    
    def check_ollama_setup(self) -> bool:
        """Verify Ollama is running and model is available"""
        if not self.ollama.is_available():
            logging.error("Ollama server is not available. Please ensure Ollama is running.")
            return False
        
        if not self.ollama.check_model_available():
            logging.error(f"Model '{self.ollama.model}' is not available. Please pull the model first:")
            logging.error(f"  ollama pull {self.ollama.model}")
            return False
        
        logging.info("Ollama setup verified successfully")
        return True
    
    def create_relevance_prompt(self, subreddit_name: str, description: str, topic: str) -> str:
        """Create a prompt to check topic relevance"""
        prompt = f"""
You are an expert at analyzing online communities and their relevance to specific topics.

Task: Determine if the subreddit r/{subreddit_name} is relevant to the topic "{topic}".

Subreddit Information:
- Name: r/{subreddit_name}
- Description: {description if description else "No description available"}

Instructions:
1. Analyze the subreddit name and description
2. Consider if this community would likely contain content related to "{topic}"
3. Respond with ONLY a number between 0.0 and 1.0 representing relevance confidence
4. 0.0 = completely unrelated, 1.0 = highly relevant

Examples:
- r/MachineLearning for topic "AI" → 0.9
- r/cooking for topic "AI" → 0.1
- r/technology for topic "programming" → 0.7
- r/cats for topic "programming" → 0.0

Relevance score for r/{subreddit_name} and topic "{topic}":
"""
        return prompt.strip()
    
    def check_topic_relevance(self, subreddit: Dict[str, Any], topic: str) -> float:
        """Check if a subreddit is relevant to the given topic"""
        name = subreddit.get('name', '')
        description = subreddit.get('description', '')
        
        prompt = self.create_relevance_prompt(name, description, topic)
        response = self.ollama.generate_response(prompt)
        
        if response is None:
            logging.warning(f"Failed to get response for r/{name}")
            return 0.0
        
        # Extract numeric score from response
        try:
            # Look for a number between 0.0 and 1.0 in the response
            import re
            numbers = re.findall(r'\b0?\.\d+\b|\b[01]\.0\b|\b[01]\b', response)
            if numbers:
                score = float(numbers[0])
                if 0.0 <= score <= 1.0:
                    return score
            
            # If no valid score found, try to parse the entire response as a float
            score = float(response.strip())
            return max(0.0, min(1.0, score))
            
        except (ValueError, IndexError):
            logging.warning(f"Could not parse relevance score from response: {response}")
            return 0.0
    
    def load_jsonl_file(self, file_path: str) -> List[Dict[str, Any]]:
        """Load subreddits from JSONL file"""
        subreddits = []
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                for line_num, line in enumerate(f, 1):
                    try:
                        data = json.loads(line.strip())
                        subreddits.append(data)
                    except json.JSONDecodeError as e:
                        logging.warning(f"Error parsing line {line_num} in {file_path}: {e}")
                        continue
            
            logging.info(f"Loaded {len(subreddits)} subreddits from {file_path}")
            return subreddits
            
        except FileNotFoundError:
            logging.error(f"File {file_path} not found")
            return []
        except Exception as e:
            logging.error(f"Error loading {file_path}: {e}")
            return []
    
    def save_filtered_results(self, filtered_subreddits: List[Dict[str, Any]], 
                            output_path: str, topic: str):
        """Save filtered results to JSONL file"""
        try:
            with open(output_path, 'w', encoding='utf-8') as f:
                for subreddit in filtered_subreddits:
                    # Add filter metadata
                    subreddit['filter_metadata'] = {
                        'topic': topic,
                        'relevance_score': subreddit.get('relevance_score', 0.0),
                        'filtered_at': time.strftime('%Y-%m-%d %H:%M:%S')
                    }
                    f.write(json.dumps(subreddit) + '\n')
            
            logging.info(f"Saved {len(filtered_subreddits)} filtered subreddits to {output_path}")
            
        except Exception as e:
            logging.error(f"Error saving filtered results: {e}")
    
    def filter_subreddits(self, input_files: List[str], topic: str, 
                         output_file: Optional[str] = None) -> List[Dict[str, Any]]:
        """Filter subreddits from input files based on topic relevance"""
        
        if not self.check_ollama_setup():
            return []
        
        # Load all subreddits from input files
        all_subreddits = []
        for file_path in input_files:
            subreddits = self.load_jsonl_file(file_path)
            all_subreddits.extend(subreddits)
        
        if not all_subreddits:
            logging.error("No subreddits loaded from input files")
            return []
        
        logging.info(f"Processing {len(all_subreddits)} subreddits for topic: {topic}")
        
        # Filter subreddits by topic relevance
        filtered_subreddits = []
        processed = 0
        
        for subreddit in all_subreddits:
            processed += 1
            name = subreddit.get('name', 'unknown')
            
            logging.info(f"Processing {processed}/{len(all_subreddits)}: r/{name}")
            
            # Check relevance
            relevance_score = self.check_topic_relevance(subreddit, topic)
            subreddit['relevance_score'] = relevance_score
            
            if relevance_score >= self.confidence_threshold:
                filtered_subreddits.append(subreddit)
                logging.info(f"✓ r/{name} - Score: {relevance_score:.2f} (INCLUDED)")
            else:
                logging.info(f"✗ r/{name} - Score: {relevance_score:.2f} (EXCLUDED)")
            
            # Add small delay to avoid overwhelming the API
            time.sleep(0.1)
        
        logging.info(f"Filtering completed: {len(filtered_subreddits)}/{len(all_subreddits)} subreddits passed the filter")
        
        # Save results if output file specified
        if output_file:
            self.save_filtered_results(filtered_subreddits, output_file, topic)
        
        return filtered_subreddits

def main():
    """Main function"""
    parser = argparse.ArgumentParser(description='Filter Reddit subreddits by topic relevance using Ollama')
    parser.add_argument('input_files', nargs='+', help='Input JSONL files containing subreddits')
    parser.add_argument('--topic', required=True, help='Topic to filter subreddits by')
    parser.add_argument('--output', help='Output file path (default: auto-generated)')
    parser.add_argument('--config', default='config.yaml', help='Configuration file path')
    parser.add_argument('--threshold', default=0.5, type=float, help='Confidence threshold (overrides config)')

    args = parser.parse_args()
    
    # Initialize filter
    filter_tool = SubredditFilter(args.config)
    
    # Override threshold if provided
    if args.threshold is not None:
        filter_tool.confidence_threshold = args.threshold
        logging.info(f"Using custom threshold: {args.threshold}")
    
    # Generate output filename if not provided
    if not args.output:
        topic_safe = "".join(c for c in args.topic if c.isalnum() or c in (' ', '-', '_')).rstrip()
        topic_safe = topic_safe.replace(' ', '_').lower()
        args.output = f"subreddits_{topic_safe}{filter_tool.output_suffix}.jsonl"
    
    # Filter subreddits
    filtered_results = filter_tool.filter_subreddits(args.input_files, args.topic, args.output)
    
    if filtered_results:
        print(f"\n✅ Successfully filtered {len(filtered_results)} relevant subreddits")
        print(f"📁 Results saved to: {args.output}")
        print(f"🎯 Topic: {args.topic}")
        print(f"📊 Threshold: {filter_tool.confidence_threshold}")
    else:
        print("\n❌ No subreddits passed the filter or an error occurred")
        sys.exit(1)

if __name__ == '__main__':
    main()
