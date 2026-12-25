
# CRDC Submission Portal Data File Upload Graphical Tool

This program is an alternative to the Uploader CLI Tool and should be used only for small data uploads to CRDC.  For large uploads (multi-gigabyte) using the Uploader CLI Tool is highly recommened.  Metadata only uploads should be done via the Submission Portal.

## Usage

1. Download the binary program from CRDC that is appropriate for your envirnoment (Windows, MacOS, Linux)
2. Create a configuration file for your submission by logging into the [CRDC Submission Portal](https:hub.datacommons.cancer.gov), and either starting a new submission or continue working on a previous submission.  The configuration file can be created by clicking on the **'Download Configuration File'** button.  Fill out the pop-up form and the configuration file will be downloaded to your computer.
3. Start the Data File Graphical Upload Tool by double clicking on the file dowloaded in Step 1.
4. Click on the **'Choose Configuration file..'** button and select the configuration file you downloaded in Step 2.
5. Review the configuration information.  If you notice errors, either edit the configuraiton file in a text editor or return to the Submission Portal and create a new configuration file.
6. If the configuratino information is correct, click on the **'Start upload'** button to start the transfer of data to CRDC.

### Stopping the upload

If there is a need to stop the upload, clicking on the **'Stop upload'** button will halt the upload and offer the choice of continuing the upload later, or deleting any partially uploaded files.  If you elect to continue the upload later, the program will restart the upload where it left off when the **'Stop upload'** button was pushed.  If you elected to delete, the upload will start at the beginning of the file that was interrupted.  Completed files are not impacted.

### Log files

If there are problems with either the program or the upload, log files are stored in the **tmp** directory.  Please include these files if you report any problems to your Concierge or the [CRDC Helpdesk](mailto:NCICRDC@mail.nih.gov?subject=Graphical%20Upload%Tool%Issue).


## WARNING

The computer running this program must remain running and attached to the network for the duration of the data transfer. Depending on the size of the data being transferred this can be several hours or even days.  If the data files are being stored on a remote system, using the Uploader CLI Tool is *highly* recommended.  