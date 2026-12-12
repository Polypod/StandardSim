"""
Text processing service.
"""

import os
import re
from typing import List, Optional
from ..utils.file_parser import FileParser, split_text_into_chunks


class TextProcessor:
    """Text processor."""
    
    @staticmethod
    def extract_from_files(file_paths: List[str]) -> str:
        """Extract text from multiple files."""
        return FileParser.extract_from_multiple(file_paths)
    
    @staticmethod
    def split_text(
        text: str,
        chunk_size: int = 500,
        overlap: int = 50
    ) -> List[str]:
        """
        Split text.
        
        Args:
            text: Raw text.
            chunk_size: Chunk size.
            overlap: Overlap size.
            
        Returns:
            List of text chunks.
        """
        return split_text_into_chunks(text, chunk_size, overlap)
    
    @staticmethod
    def preprocess_text(text: str) -> str:
        """
        Preprocess text.
        - Remove extra whitespace
        - Normalize line breaks
        
        Args:
            text: Raw text.
            
        Returns:
            Processed text.
        """
        import re
        
        # Normalize line breaks
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        
        # Remove consecutive blank lines (keep at most two line breaks)
        text = re.sub(r'\n{3,}', '\n\n', text)
        
        # Trim leading and trailing whitespace per line
        lines = [line.strip() for line in text.split('\n')]
        text = '\n'.join(lines)
        
        return text.strip()
    
    @staticmethod
    def get_text_stats(text: str) -> dict:
        """Get text statistics."""
        return {
            "total_chars": len(text),
            "total_lines": text.count('\n') + 1,
            "total_words": len(text.split()),
        }

    @staticmethod
    def chunk_sources(text: str, chunks: List[str]) -> List[List[str]]:
        """
        Source documents of each chunk: the document whose `=== <file name> ===` header (written
        when a project's files are joined) precedes the chunk, plus any document whose header lies
        inside it (a chunk across a file boundary), names without the extension.
        Chunks come from split_text(text) in order, so each is found after the previous one.
        """
        headers = [(m.start(), os.path.splitext(m.group(1).strip())[0])
                   for m in re.finditer(r'^=== (.+?) ===$', text, re.M)]
        sources: List[List[str]] = []
        pos = 0
        for chunk in chunks:
            found = text.find(chunk, pos)
            if found < 0:  # split_text normalised the chunk; locate it by its start
                found = text.find(chunk.strip()[:200], pos)
            if found >= 0:
                pos = found
            end = pos + len(chunk)
            names = [name for start, name in headers if start <= pos][-1:]
            names += [name for start, name in headers if pos < start < end]
            sources.append(names)
        return sources
