"""
MiroFish Backend startup entry point
"""

import os
import sys

# Fix Windows console encoding issues: set UTF-8 before all imports
if sys.platform == 'win32':
    # Set environment variable to ensure Python uses UTF-8
    os.environ.setdefault('PYTHONIOENCODING', 'utf-8')
    # Reconfigure standard output streams to UTF-8
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# Add project root directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app
from app.config import Config


def debug_mode_parent() -> bool:
    """The debug reloader's watcher process (it only restarts the child that serves requests)."""
    return Config.DEBUG and os.environ.get('WERKZEUG_RUN_MAIN') != 'true'


def main():
    """Main function"""
    # Validate configuration
    errors = Config.validate()
    if errors:
        print("Configuration errors:")
        for err in errors:
            print(f"  - {err}")
        print("\nPlease check the configuration in the .env file")
        sys.exit(1)
    
    # Create application
    app = create_app()
    
    # Take over simulations that outlived the previous backend. Here, not in create_app: only the process that
    # serves requests may adopt them (create_app also runs in tests and tools); with the debug reloader, its child.
    if not debug_mode_parent():
        from app.services.simulation_runner import SimulationRunner
        SimulationRunner.reattach_running_simulations()
    
    # Get runtime configuration
    host = os.environ.get('FLASK_HOST', '0.0.0.0')
    port = int(os.environ.get('FLASK_PORT', 5001))
    debug = Config.DEBUG
    
    # Start service
    app.run(host=host, port=port, debug=debug, threaded=True)


if __name__ == '__main__':
    main()

