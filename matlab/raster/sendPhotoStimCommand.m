function reply = sendPhotoStimCommand(command, localPort)
%SENDPHOTOSTIMCOMMAND Send PREP/ARM/STATUS/STOP to the local listener.
if nargin < 2 || isempty(localPort), localPort = 5012; end
socket=java.net.DatagramSocket();
socket.setSoTimeout(5000);
bytes=unicode2native(char(command),'UTF-8');
address=java.net.InetAddress.getByName('127.0.0.1');
socket.send(java.net.DatagramPacket(bytes,numel(bytes),address,localPort));
response=zeros(4096,1,'uint8');
packet=java.net.DatagramPacket(response,numel(response));
try
    socket.receive(packet);
    reply=native2unicode(response(1:packet.getLength())','UTF-8');
catch ME
    reply=['ERROR ' ME.message];
end
socket.close();
end
